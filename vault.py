"""Vault drives: Obsidian Markdown read the way Advanced Vault reads it, for a drive with ``type: vault``.

Ported from Advanced Vault's reader (the ``Vault`` class and its Markdown renderer) without its profile and
settings layer: here the vault is a drive's folder, chosen in this plugin's settings. Reading never writes, not
the vault, not ``.obsidian/``, not a cache on disk. Every path a caller names is checked against the vault root
first (no absolute paths, no ``..``, no hidden segments, no symlink that leaves the vault). Notes are written
through the drive's file operations (``fsops``), never from here.
"""
from __future__ import annotations

import base64
import fnmatch
import os
import re
import threading
import time
import urllib.parse
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

NOTE_EXT = ".md"
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
          ".webp": "image/webp", ".svg": "image/svg+xml", ".bmp": "image/bmp", ".avif": "image/avif"}
MAX_NOTE_BYTES = 2 * 1024 * 1024
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_FILES = 20_000
MAX_RESULTS = 50
SEARCH_SECONDS = 4.0
OBSIDIAN_UP = 6            # how many parent folders to look through for the vault's .obsidian folder


class VaultError(Exception):
    """A request the vault refuses: a path outside it, a file too large. The message is safe to show on the
    page."""


def obsidian_vault(path: Path) -> tuple[Optional[str], str]:
    """The Obsidian vault holding ``path`` (the nearest folder with ``.obsidian/``) and ``path``'s place in it.
    Only looks for the folder; never reads it. ``(None, "")`` when there is none: no guessed vault name, so the
    page shows no Open in Obsidian button rather than a link to a vault that does not exist."""
    try:
        here = path.resolve()
    except OSError:
        return None, ""
    for up, folder in enumerate([here, *here.parents]):
        if up > OBSIDIAN_UP:
            break
        if (folder / ".obsidian").is_dir():
            rel = here.relative_to(folder).as_posix()
            return folder.name, "" if rel == "." else rel
    return None, ""


# --------------------------------------------------------------------------- the vault

_cache_lock = threading.Lock()
_link_cache: dict[tuple, list[str]] = {}       # (file, mtime_ns, size) -> raw link targets
_LINK_CACHE_MAX = 50_000


class Vault:
    """One vault root. Every path in and out is relative to it, with ``/`` separators."""

    def __init__(self, path: str, ignore: Optional[list[str]] = None, vault_id: str = ""):
        try:
            self.root = Path(path).expanduser().resolve(strict=True)
        except (OSError, RuntimeError):
            raise VaultError("The vault folder is missing.")
        if not self.root.is_dir():
            raise VaultError("The vault path is not a folder.")
        self.id = vault_id
        self.ignore = [p.strip().strip("/") for p in (ignore or []) if p and p.strip().strip("/")]
        self.obsidian_name, self.obsidian_prefix = obsidian_vault(self.root)
        self._files: Optional[list[str]] = None
        self._fileset: Optional[set[str]] = None
        self._names_cache: Optional[dict[str, list[str]]] = None
        self.truncated = False

    # ------------------------------------------------------------------ paths

    def ignored(self, rel: str) -> bool:
        parts = rel.split("/")
        for pat in self.ignore:
            if fnmatch.fnmatch(rel, pat) or any(fnmatch.fnmatch(p, pat) for p in parts):
                return True
        return False

    def resolve(self, rel: Any) -> Path:
        """The file ``rel`` names inside the vault, or VaultError. Refuses absolute paths, ``..``, hidden
        segments (``.obsidian``), ignored paths and anything a symlink takes outside the vault."""
        if not isinstance(rel, str) or not rel or len(rel) > 1024 or "\x00" in rel or "\\" in rel:
            raise VaultError("Not a vault path.")
        if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or "://" in rel:
            raise VaultError("Absolute paths are not allowed.")
        parts = rel.split("/")
        if any(p in ("", ".", "..") for p in parts):
            raise VaultError("Not a vault path.")
        if any(p.startswith(".") for p in parts):
            raise VaultError("Hidden files are not shown.")
        if self.ignored(rel):
            raise VaultError("That path is ignored.")
        try:
            real = (self.root / rel).resolve(strict=True)
        except (OSError, RuntimeError):
            raise VaultError("No such file in the vault.")
        if real != self.root and self.root not in real.parents:
            raise VaultError("That path leaves the vault.")
        if not self._visible_target(real):
            raise VaultError("Hidden files are not shown.")  # a link into .obsidian/ or an ignored folder
        if not real.is_file():
            raise VaultError("Not a file.")
        return real

    def _visible_target(self, real: Path) -> bool:
        """False when a resolved path inside the vault sits under a hidden or ignored segment."""
        try:
            rel = real.relative_to(self.root).as_posix()
        except ValueError:
            return False
        if rel == ".":
            return True
        return not any(p.startswith(".") for p in rel.split("/")) and not self.ignored(rel)

    def _inside(self, path: Path) -> bool:
        """A symlink counts only when its target is in the vault and not under a hidden or ignored segment."""
        try:
            real = path.resolve(strict=True)
        except (OSError, RuntimeError):
            return False
        return (real == self.root or self.root in real.parents) and self._visible_target(real)

    def files(self) -> list[str]:
        """Every visible file, relative, sorted. Hidden and ignored entries are skipped; a symlink counts only
        when it stays inside the vault; directory symlinks are never followed."""
        if self._files is not None:
            return self._files
        out: list[str] = []
        for top, dirs, names in os.walk(self.root, followlinks=False):
            base = Path(top)
            rel_top = base.relative_to(self.root).as_posix()
            rel_top = "" if rel_top == "." else rel_top + "/"
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not self.ignored(rel_top + d)
                             and not (base / d).is_symlink())
            for n in sorted(names):
                rel = rel_top + n
                if n.startswith(".") or self.ignored(rel):
                    continue
                if (base / n).is_symlink() and not self._inside(base / n):
                    continue
                out.append(rel)
                if len(out) >= MAX_FILES:
                    self.truncated = True
                    self._files = out
                    return out
        self._files = out
        return out

    def notes(self) -> list[str]:
        return [f for f in self.files() if f.lower().endswith(NOTE_EXT)]

    def tree(self) -> dict:
        """Folders, notes, images and other files as a nested tree (folders first)."""
        root: dict = {"name": self.root.name, "path": "", "type": "dir", "children": []}
        folders = {"": root}
        for rel in self.files():
            parts = rel.split("/")
            for i in range(1, len(parts)):
                key = "/".join(parts[:i])
                if key not in folders:
                    node = {"name": parts[i - 1], "path": key, "type": "dir", "children": []}
                    folders["/".join(parts[:i - 1])]["children"].append(node)
                    folders[key] = node
            folders["/".join(parts[:-1])]["children"].append(
                {"name": parts[-1], "path": rel, "type": kind_of(rel)})

        def order(node: dict) -> None:
            kids = node.get("children")
            if kids is None:
                return
            kids.sort(key=lambda n: (n["type"] != "dir", n["name"].lower()))
            for k in kids:
                order(k)
        order(root)
        return root

    # ------------------------------------------------------------------ links

    def _names(self) -> dict[str, list[str]]:
        """Lower-cased link names -> files: notes by name without ``.md``, every file by its full name."""
        if self._names_cache is not None:
            return self._names_cache
        names: dict[str, list[str]] = {}
        for rel in self.files():
            leaf = rel.rsplit("/", 1)[-1].lower()
            names.setdefault(leaf, []).append(rel)
            if leaf.endswith(NOTE_EXT):
                names.setdefault(leaf[:-len(NOTE_EXT)], []).append(rel)
        self._names_cache = names
        return names

    def link_target(self, target: str, source: str = "", names: Optional[dict] = None,
                    relative: bool = False) -> Optional[str]:
        """Where ``[[target]]`` in ``source`` points, the way Obsidian picks: an exact path first, then a name
        match, nearest to the source folder. A relative Markdown link (``relative=True``) is read from the
        source note's folder first, then from the vault root, and never by name alone."""
        target = urllib.parse.unquote(target.split("#", 1)[0].split("|", 1)[0]).strip().replace("\\", "/")
        if not target:
            return source or None
        if self._fileset is None:
            self._fileset = set(self.files())
        files = self._fileset
        folder = source.rsplit("/", 1)[0] if "/" in source else ""
        tries = [target, target + NOTE_EXT]
        if folder and not target.startswith("/"):
            beside = [f"{folder}/{target}", f"{folder}/{target}{NOTE_EXT}"]
            tries = beside + tries if relative else tries + beside
        for t in tries:
            t = _normal(t)
            if t and t in files:
                return t
        if relative:  # a Markdown link names a path, never a bare note name
            return None
        names = self._names() if names is None else names
        leaf = target.rsplit("/", 1)[-1].lower()
        found = names.get(leaf) or []
        if "/" in target:  # a partial path: must end with it
            suffix = target.lower().lstrip("/")
            found = [f for f in found if f.lower().endswith(suffix) or f.lower().endswith(suffix + NOTE_EXT)]
        if not found:
            return None
        return sorted(found, key=lambda f: (not f.startswith(folder + "/") if folder else False, f.count("/"), f))[0]

    def _raw_links(self, rel: str) -> list[tuple[str, bool]]:
        path = self.root / rel
        try:
            st = path.stat()
        except OSError:
            return []
        key = (str(path), st.st_mtime_ns, st.st_size)
        with _cache_lock:
            hit = _link_cache.get(key)
        if hit is not None:
            return hit
        if st.st_size > MAX_NOTE_BYTES:
            links: list[tuple[str, bool]] = []
        else:
            links = raw_link_refs(_read_text(path))
        with _cache_lock:
            if len(_link_cache) > _LINK_CACHE_MAX:
                _link_cache.clear()
            _link_cache[key] = links
        return links

    def backlinks(self, rel: str) -> list[dict]:
        """Notes that link to ``rel``."""
        names = self._names()
        out = []
        for other in self.notes():
            if other == rel:
                continue
            if any(self.link_target(t, other, names, relative=r) == rel for t, r in self._raw_links(other)):
                out.append({"path": other, "title": title_of(other)})
        return sorted(out, key=lambda r: r["title"].lower())

    # ------------------------------------------------------------------ reading

    def note(self, rel: str) -> dict:
        path = self.resolve(rel)
        if not rel.lower().endswith(NOTE_EXT):
            raise VaultError("Not a note.")
        st = path.stat()
        if st.st_size > MAX_NOTE_BYTES:
            raise VaultError("That note is too large to show (over 2 MB).")
        text = _read_text(path)
        meta, body = split_frontmatter(text)
        names = self._names()
        blocks = Renderer(self, rel, names).blocks(body)
        return {"path": rel, "title": title_of(rel), "frontmatter": meta, "blocks": blocks,
                "backlinks": self.backlinks(rel), "modified": st.st_mtime, "size": st.st_size,
                "obsidian_url": self.obsidian_url(rel)}

    def image(self, rel: str) -> dict:
        path = self.resolve(rel)
        mime = IMAGES.get(path.suffix.lower())
        if not mime:
            raise VaultError("Not an image.")
        size = path.stat().st_size
        if size > MAX_IMAGE_BYTES:
            raise VaultError("That image is too large to show (over 10 MB).")
        with open(path, "rb") as fh:
            data = fh.read(MAX_IMAGE_BYTES + 1)
        return {"path": rel, "mime": mime, "size": size,
                "data_url": f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"}

    def obsidian_url(self, rel: str) -> Optional[str]:
        if not self.obsidian_name:
            return None
        inside = f"{self.obsidian_prefix}/{rel}" if self.obsidian_prefix else rel
        if inside.lower().endswith(NOTE_EXT):
            inside = inside[:-len(NOTE_EXT)]
        q = urllib.parse.urlencode({"vault": self.obsidian_name, "file": inside}, quote_via=urllib.parse.quote)
        return f"obsidian://open?{q}"

    def search(self, query: str, limit: int = MAX_RESULTS) -> dict:
        """Notes whose name or text holds every word of ``query`` (case-insensitive), name matches first."""
        words = [w for w in str(query or "").lower().split() if w]
        if not words or sum(len(w) for w in words) < 2:
            return {"query": query, "results": [], "partial": False}
        started, partial = time.monotonic(), False
        by_name, by_text = [], []
        for rel in self.notes():
            if len(by_name) + len(by_text) >= limit * 4:
                partial = True
                break
            if time.monotonic() - started > SEARCH_SECONDS:
                partial = True
                break
            name = rel.lower()
            if all(w in name for w in words):
                by_name.append({"path": rel, "title": title_of(rel), "snippet": ""})
                continue
            path = self.root / rel
            try:
                if path.stat().st_size > MAX_NOTE_BYTES:
                    continue
            except OSError:
                continue
            text = _read_text(path)
            low = text.lower()
            if all(w in low for w in words):
                by_text.append({"path": rel, "title": title_of(rel), "snippet": snippet(text, low.find(words[0]))})
        return {"query": query, "results": (by_name + by_text)[:limit], "partial": partial}


# --------------------------------------------------------------------------- text helpers

def _normal(rel: str) -> str:
    parts: list[str] = []
    for p in rel.strip("/").split("/"):
        if p in ("", "."):
            continue
        if p == "..":
            if not parts:
                return ""
            parts.pop()
        else:
            parts.append(p)
    return "/".join(parts)


def _read_text(path: Path) -> str:
    with open(path, "rb") as fh:
        raw = fh.read(MAX_NOTE_BYTES + 1)
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def kind_of(rel: str) -> str:
    ext = os.path.splitext(rel)[1].lower()
    return "note" if ext == NOTE_EXT else "image" if ext in IMAGES else "file"


def title_of(rel: str) -> str:
    leaf = rel.rsplit("/", 1)[-1]
    return leaf[:-len(NOTE_EXT)] if leaf.lower().endswith(NOTE_EXT) else leaf


def snippet(text: str, at: int, width: int = 160) -> str:
    at = max(at, 0)
    start = max(0, at - width // 3)
    piece = re.sub(r"\s+", " ", text[start:start + width]).strip()
    return ("…" if start else "") + piece + ("…" if start + width < len(text) else "")


WIKILINK_RE = re.compile(r"!?\[\[([^\[\]\n]+?)\]\]")
MDLINK_RE = re.compile(r"!?\[[^\]\n]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCE_RE = re.compile(r"^(\s*)(```|~~~)")


def raw_links(text: str) -> list[str]:
    """Every link target in a note (wikilinks and relative Markdown links), outside code."""
    return [t for t, _ in raw_link_refs(text)]


def raw_link_refs(text: str) -> list[tuple[str, bool]]:
    """``(target, relative)`` for every link in a note, outside code; ``relative`` is true for Markdown links."""
    _, body = split_frontmatter(text)
    body = re.sub(r"(?ms)^([ \t]*)(```|~~~).*?^\1\2[ \t]*$", "", body)
    body = re.sub(r"`[^`\n]*`", "", body)
    out = [(m.group(1), False) for m in WIKILINK_RE.finditer(body)]
    out += [(m.group(1), True) for m in MDLINK_RE.finditer(body) if not _external(m.group(1))]
    return out


def _external(href: str) -> bool:
    return bool(re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", href)) or href.startswith("#")


def split_frontmatter(text: str) -> tuple[dict, str]:
    """``(properties, body)``. Properties come from a leading ``---`` YAML block."""
    if not text.startswith("---\n"):
        return {}, text
    end = re.search(r"^(---|\.\.\.)\s*$", text[4:], re.M)
    if not end:
        return {}, text
    raw, body = text[4:4 + end.start()], text[4 + end.end():].lstrip("\n")
    return _json_safe(parse_yaml(raw)), body


def parse_yaml(raw: str) -> dict:
    try:
        from hermes_yaml import safe_load
        data = safe_load(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return _simple_yaml(raw)


def _simple_yaml(raw: str) -> dict:
    """``key: value`` and ``- item`` lists, for when Hermes' YAML loader is not there."""
    out: dict = {}
    key = None
    for line in raw.split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^([^\s:#][^:]*):\s*(.*)$", line)
        if m:
            key, value = m.group(1).strip(), m.group(2).strip()
            if value.startswith("[") and value.endswith("]"):
                out[key] = [v.strip().strip("'\"") for v in value[1:-1].split(",") if v.strip()]
            else:
                out[key] = value.strip("'\"") if value else []
        elif key and re.match(r"^\s*-\s+", line):
            if not isinstance(out.get(key), list):
                out[key] = []
            out[key].append(re.sub(r"^\s*-\s+", "", line).strip().strip("'\""))
    return out


def _json_safe(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v, depth + 1) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def slug(text: str) -> str:
    return re.sub(r"[^\w\- ]", "", text.lower()).strip().replace(" ", "-")


# --------------------------------------------------------------------------- Markdown -> page nodes

class Renderer:
    """Obsidian Markdown to a small JSON tree the page draws with React elements (never as raw HTML).

    Blocks: ``h`` (level, id, c), ``p`` (c), ``code`` (lang, text), ``quote`` (c), ``callout`` (kind, title, c,
    folded), ``list`` (ordered, start, items: [{task, c}]), ``table`` (align, head, rows), ``hr``.
    Inlines: ``text`` (v), ``b``/``i``/``s``/``mark`` (c), ``code`` (v), ``br``, ``link`` (href, c),
    ``wikilink`` (path, anchor, c, missing), ``tag`` (v), ``image`` (path, alt, width), ``embed`` (path, kind,
    target, missing)."""

    LIST_RE = re.compile(r"^( *)([-*+]|\d{1,9}[.)])(?: +(.*))?$")
    HR_RE = re.compile(r"^ {0,3}([-*_])( *\1){2,} *$")
    TABLE_SEP_RE = re.compile(r"^ *\|? *:?-{2,}:? *(\| *:?-{2,}:? *)*\|? *$")
    INLINE_RE = re.compile(
        r"(?P<code>`+)(?P<codev>.+?)(?P=code)"
        r"|(?P<embed>!\[\[(?P<embedv>[^\[\]\n]+?)\]\])"
        r"|(?P<img>!\[(?P<imgalt>[^\]\n]*)\]\((?P<imgsrc>[^)\s]+)(?:\s+\"[^\"]*\")?\))"
        r"|(?P<wl>\[\[(?P<wlv>[^\[\]\n]+?)\]\])"
        r"|(?P<link>\[(?P<linktext>[^\]\n]+)\]\((?P<linkhref>[^)\s]+)(?:\s+\"[^\"]*\")?\))"
        r"|(?P<auto><(?P<autov>https?://[^>\s]+)>)"
        r"|(?P<url>(?<![\w(<\"'])https?://[^\s<>()\[\]]+[^\s<>()\[\].,;:!?'\"])"
        r"|(?P<bold>\*\*(?P<boldv>[^\s*](?:.*?[^\s*])?)\*\*|__(?P<boldv2>[^\s_](?:.*?[^\s_])?)__)"
        r"|(?P<strike>~~(?P<strikev>.+?)~~)"
        r"|(?P<mark>==(?P<markv>[^=\n]+?)==)"
        r"|(?P<ital>\*(?P<italv>[^\s*](?:[^*]*?[^\s*])?)\*|(?<![\w])_(?P<italv2>[^\s_](?:[^_]*?[^\s_])?)_(?![\w]))"
        r"|(?P<tag>(?<![\w&#/])#(?P<tagv>[A-Za-z_][\w/-]*))"
        r"|(?P<math>(?<![\\$])\$(?P<mathv>[^$\s](?:[^$\n]*?[^$\s])?)\$(?!\d))"
        r"|(?P<brk>\\\n| {2,}\n|\n)"
        r"|(?P<esc>\\(?P<escv>[\\`*_{}\[\]()#+\-.!|=~<>$]))")

    def __init__(self, vault: Vault, source: str, names: Optional[dict] = None):
        self.vault, self.source = vault, source
        self.names = names if names is not None else vault._names()

    # ------------------------------------------------------------------ blocks

    def blocks(self, text: str, depth: int = 0) -> list[dict]:
        text = re.sub(r"(?s)%%.*?%%", "", text)  # Obsidian comments
        lines = text.split("\n")
        out: list[dict] = []
        i = 0
        while i < len(lines):
            line = lines[i]
            if not line.strip():
                i += 1
                continue
            fence = FENCE_RE.match(line)
            if fence:
                mark, indent = fence.group(2), len(fence.group(1))
                lang = line.strip()[3:].strip().split(" ")[0]
                body, i = [], i + 1
                while i < len(lines) and not lines[i].strip().startswith(mark):
                    body.append(lines[i][indent:] if lines[i][:indent].strip() == "" else lines[i])
                    i += 1
                out.append({"t": "code", "lang": lang[:30], "text": "\n".join(body)})
                i += 1
                continue
            if line.strip() == "$$":
                body, i = [], i + 1
                while i < len(lines) and lines[i].strip() != "$$":
                    body.append(lines[i])
                    i += 1
                out.append({"t": "code", "lang": "math", "text": "\n".join(body)})
                i += 1
                continue
            m = re.match(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$", line)
            if m:
                out.append({"t": "h", "level": len(m.group(1)), "id": slug(m.group(2)), "c": self.inline(m.group(2))})
                i += 1
                continue
            if self.HR_RE.match(line):
                out.append({"t": "hr"})
                i += 1
                continue
            if line.lstrip().startswith(">"):
                quoted = []
                while i < len(lines) and lines[i].lstrip().startswith(">"):
                    quoted.append(re.sub(r"^\s*> ?", "", lines[i]))
                    i += 1
                out.append(self._quote(quoted, depth))
                continue
            first = self.LIST_RE.match(line)
            if first and not self.HR_RE.match(line):
                ordered = first.group(2)[0].isdigit()
                chunk = [line]
                i += 1
                while i < len(lines):
                    nxt = lines[i]
                    other = self.LIST_RE.match(nxt)
                    if other and len(other.group(1)) <= len(first.group(1)) and other.group(2)[0].isdigit() != ordered:
                        break  # a list of the other kind starts here
                    if not nxt.strip():
                        if i + 1 < len(lines) and (lines[i + 1].startswith(" ") or self.LIST_RE.match(lines[i + 1])):
                            chunk.append(nxt)
                            i += 1
                            continue
                        break
                    if self.LIST_RE.match(nxt) or nxt.startswith(" ") or nxt.startswith("\t"):
                        chunk.append(nxt.replace("\t", "    "))
                        i += 1
                        continue
                    break
                out.append(self._list(chunk, depth))
                continue
            if "|" in line and i + 1 < len(lines) and self.TABLE_SEP_RE.match(lines[i + 1]) and "-" in lines[i + 1]:
                rows = [line, lines[i + 1]]
                i += 2
                while i < len(lines) and "|" in lines[i] and lines[i].strip():
                    rows.append(lines[i])
                    i += 1
                out.append(self._table(rows))
                continue
            para = [line]
            i += 1
            while i < len(lines) and lines[i].strip() and not self._starts_block(lines, i):
                para.append(lines[i])
                i += 1
            out.append({"t": "p", "c": self.inline("\n".join(para))})
        return out

    def _starts_block(self, lines: list[str], i: int) -> bool:
        line = lines[i]
        return bool(FENCE_RE.match(line) or re.match(r"^ {0,3}#{1,6}\s", line) or self.HR_RE.match(line)
                    or line.lstrip().startswith(">") or self.LIST_RE.match(line) or line.strip() == "$$")

    def _quote(self, lines: list[str], depth: int) -> dict:
        m = re.match(r"^\[!(\w[\w-]*)\]([+-]?)\s*(.*)$", lines[0].strip()) if lines else None
        inner = self.blocks("\n".join(lines[1:] if m else lines), depth + 1) if depth < 8 else []
        if m:
            kind = m.group(1).lower()
            return {"t": "callout", "kind": kind, "folded": m.group(2) == "-",
                    "title": self.inline(m.group(3) or kind.capitalize()), "c": inner}
        return {"t": "quote", "c": inner}

    def _list(self, lines: list[str], depth: int) -> dict:
        first = self.LIST_RE.match(lines[0])
        base = len(first.group(1))
        ordered = first.group(2)[0].isdigit()
        items: list[list[str]] = []
        for line in lines:
            m = self.LIST_RE.match(line)
            if m and len(m.group(1)) <= base + 1 and (m.group(2)[0].isdigit() == ordered):
                items.append([m.group(3) or ""])
            elif items:
                items[-1].append(line[base + 2:] if line[:base + 2].strip() == "" else line.strip())
        out = []
        for item in items:
            head = item[0]
            task = None
            tm = re.match(r"^\[([ xX/-])\]\s?(.*)$", head)
            if tm:
                task, head = tm.group(1) != " ", tm.group(2)
            rest = "\n".join(item[1:])
            content = [{"t": "p", "c": self.inline(head)}] if head.strip() else []
            if rest.strip():
                # Continuation lines without a list marker belong to the first paragraph.
                cont, more = [], rest.split("\n")
                while more and more[0].strip() and not self.LIST_RE.match(more[0]) and not more[0].startswith(" "):
                    cont.append(more.pop(0))
                if cont and content:
                    content[0]["c"] += [{"t": "br"}] + self.inline("\n".join(cont))
                elif cont:
                    content.append({"t": "p", "c": self.inline("\n".join(cont))})
                if depth < 8:
                    content += self.blocks(_dedent("\n".join(more)), depth + 1)
            out.append({"task": task, "c": content})
        start = int(re.match(r"\d+", first.group(2)).group(0)) if ordered else 1
        return {"t": "list", "ordered": ordered, "start": start, "items": out}

    def _table(self, rows: list[str]) -> dict:
        def cells(row: str) -> list[str]:
            row = row.strip()
            if row.startswith("|"):
                row = row[1:]
            if row.endswith("|") and not row.endswith("\\|"):
                row = row[:-1]
            return [c.strip() for c in re.split(r"(?<!\\)\|", row)]
        align = []
        for c in cells(rows[1]):
            align.append("center" if c.startswith(":") and c.endswith(":") else "right" if c.endswith(":")
                         else "left" if c.startswith(":") else "")
        head = [self.inline(c) for c in cells(rows[0])]
        body = [[self.inline(c) for c in cells(r)] for r in rows[2:]]
        return {"t": "table", "align": align, "head": head, "rows": body}

    # ------------------------------------------------------------------ inlines

    def inline(self, text: str, depth: int = 0) -> list[dict]:
        out: list[dict] = []
        pos = 0

        def text_node(v: str) -> None:
            if not v:
                return
            if out and out[-1]["t"] == "text":
                out[-1]["v"] += v
            else:
                out.append({"t": "text", "v": v})

        for m in self.INLINE_RE.finditer(text):
            text_node(text[pos:m.start()])
            pos = m.end()
            g = m.lastgroup
            if m.group("code"):
                out.append({"t": "code", "v": m.group("codev").strip() if len(m.group("code")) > 1 else m.group("codev")})
            elif m.group("embed"):
                out.append(self._embed(m.group("embedv")))
            elif m.group("img"):
                out.append(self._image(m.group("imgsrc"), m.group("imgalt")))
            elif m.group("wl"):
                out.append(self._wikilink(m.group("wlv")))
            elif m.group("link"):
                out.append(self._link(m.group("linkhref"), m.group("linktext"), depth))
            elif m.group("auto"):
                out.append({"t": "link", "href": m.group("autov"), "c": [{"t": "text", "v": m.group("autov")}]})
            elif m.group("url"):
                out.append({"t": "link", "href": m.group("url"), "c": [{"t": "text", "v": m.group("url")}]})
            elif m.group("bold"):
                out.append({"t": "b", "c": self._nest(m.group("boldv") or m.group("boldv2"), depth)})
            elif m.group("strike"):
                out.append({"t": "s", "c": self._nest(m.group("strikev"), depth)})
            elif m.group("mark"):
                out.append({"t": "mark", "c": self._nest(m.group("markv"), depth)})
            elif m.group("ital"):
                out.append({"t": "i", "c": self._nest(m.group("italv") or m.group("italv2"), depth)})
            elif m.group("tag"):
                out.append({"t": "tag", "v": m.group("tagv")})
            elif m.group("math"):
                out.append({"t": "code", "v": m.group("mathv")})
            elif m.group("brk"):
                out.append({"t": "br"})
            elif m.group("esc"):
                text_node(m.group("escv"))
            else:  # pragma: no cover - every alternative is named above
                text_node(m.group(0) if g else "")
        text_node(text[pos:])
        return out

    def _nest(self, text: str, depth: int) -> list[dict]:
        return self.inline(text, depth + 1) if depth < 6 else [{"t": "text", "v": text}]

    def _wikilink(self, raw: str) -> dict:
        target, _, alias = raw.partition("|")
        name, _, anchor = target.partition("#")
        path = self.vault.link_target(target, self.source, self.names)
        label = alias.strip() or (f"{name.strip()} › {anchor.strip()}" if anchor and name.strip() else
                                  anchor.strip() if anchor else name.strip())
        return {"t": "wikilink", "path": path, "anchor": slug(anchor.lstrip("^")) if anchor else "",
                "missing": path is None, "c": [{"t": "text", "v": label}]}

    def _embed(self, raw: str) -> dict:
        target, _, size = raw.partition("|")
        path = self.vault.link_target(target, self.source, self.names)
        kind = kind_of(path) if path else kind_of(target.split("#", 1)[0])
        if kind == "image":
            width = int(size.split("x")[0]) if re.match(r"^\d{1,4}(x\d{1,4})?$", size.strip()) else None
            return {"t": "image", "path": path, "alt": target, "width": width, "missing": path is None}
        return {"t": "embed", "path": path, "kind": kind, "target": target.strip(), "missing": path is None}

    def _image(self, src: str, alt: str) -> dict:
        if _external(src):  # remote images are not fetched: shown as a link instead
            return {"t": "link", "href": src, "c": [{"t": "text", "v": alt or src}]}
        path = self.vault.link_target(urllib.parse.unquote(src), self.source, self.names, relative=True)
        width = int(alt.rsplit("|", 1)[1]) if re.match(r"^.*\|\d{1,4}$", alt) else None
        return {"t": "image", "path": path, "alt": alt.split("|")[0], "width": width, "missing": path is None}

    def _link(self, href: str, label: str, depth: int) -> dict:
        content = self._nest(label, depth)
        if _external(href):
            if href.startswith("#"):
                return {"t": "wikilink", "path": self.source, "anchor": slug(urllib.parse.unquote(href[1:])),
                        "missing": False, "c": content}
            scheme = href.split(":", 1)[0].lower()
            if scheme not in ("http", "https", "mailto", "obsidian"):
                return {"t": "text", "v": label}
            return {"t": "link", "href": href, "c": content}
        target, _, anchor = href.partition("#")
        path = self.vault.link_target(target, self.source, self.names, relative=True)
        return {"t": "wikilink", "path": path, "anchor": slug(urllib.parse.unquote(anchor)) if anchor else "",
                "missing": path is None, "c": content}


def _dedent(text: str) -> str:
    lines = text.split("\n")
    widths = [len(l) - len(l.lstrip(" ")) for l in lines if l.strip()]
    cut = min(widths) if widths else 0
    return "\n".join(l[cut:] for l in lines)

