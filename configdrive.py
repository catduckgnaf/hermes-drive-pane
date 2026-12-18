"""The Hermes config drive (``type: hermes-config``): the active profile's own YAML and JSON files.

What it shows: the profile home's top-level ``*.yaml``, ``*.yml`` and ``*.json`` files and ``SOUL.md``, cron's
files, and plugin config files under ``plugins/``. Nothing else: never ``.env``, ``auth.json``, keys or any name
that looks like a credential, never another profile (``profiles/`` is not listed), sessions, logs or memories.

Secrets in what it shows are masked: a value under a key that names a secret (``api_key``, ``token``,
``password``, ...) is replaced by a placeholder, ``__hidden_N__``. A save that sends a placeholder back
unchanged keeps the original value; a placeholder the file does not have is refused. Saves are parsed first and
refused if they do not parse. Generated files (``SOUL.md``, a profile's copy of the fleet policy) open
read-only, with a note naming the file to edit instead.

The file is written in place by ``fsops`` (temp file + rename). Hermes' ``save_config()`` is never called: it
writes the root home's config, not the active profile's.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from . import core

CONFIG_EXT = (".yaml", ".yml", ".json")
TOP_FILES = ("SOUL.md",)
# Folders under the profile home that are listed, and how deep below them.
FOLDERS = {"cron": 0, "plugins": 3}
SKIP_DIRS = {"node_modules", "__pycache__", "dist", "build", "tests", "assets", "venv"}
SECRET_FILE = re.compile(
    r"(^\.|^auth\.json$|credential|secret|token|password|passwd|cookie|\.pem$|\.key$|\.p12$|\.pfx$|"
    r"^id_(rsa|dsa|ecdsa|ed25519)|\.netrc$|oauth)", re.I)
SECRET_WORDS = ("apikey", "secret", "password", "passwd", "credential", "privatekey", "accesskey",
                "authtoken", "authorization", "bearer", "cookie", "sessionkey", "webhookurl")
PLACEHOLDER = re.compile(r"__hidden_(\d{1,4})__")
GENERATED = {
    # name: (where to edit instead, only in a named profile)
    "SOUL.md": ("the personality sources it is generated from, then rebuild it", False),
    "model-fleet-policy.yaml": ("the root home's model-fleet-policy.yaml, then sync the profiles", True),
}


# --------------------------------------------------------------------------- what is shown

def _name_ok(name: str) -> bool:
    return bool(name) and not SECRET_FILE.search(name)


def visible(rel: str, is_dir: bool) -> bool:
    """Whether ``rel`` (inside the profile home) is listed: a config file, or a folder on the way to one."""
    parts = rel.split("/")
    if not all(_name_ok(p) for p in parts):
        return False
    if any(p in SKIP_DIRS for p in parts[:-1 if not is_dir else None]):
        return False
    if is_dir:
        top = parts[0]
        return top in FOLDERS and len(parts) - 1 <= FOLDERS[top]
    leaf = parts[-1]
    is_config = leaf.lower().endswith(CONFIG_EXT)
    if len(parts) == 1:
        return is_config or leaf in TOP_FILES
    top = parts[0]
    return top in FOLDERS and len(parts) - 2 <= FOLDERS[top] and is_config


def visible_path(rel: str) -> bool:
    """For a request: ``rel`` is a listed file or folder (its kind is not known yet, so either counts)."""
    return visible(rel, True) or visible(rel, False)


def generated_note(rel: str) -> Optional[str]:
    """Why ``rel`` is read-only on this drive, naming the file to edit instead; ``None`` when it is editable."""
    notes = {k: v for k, v in GENERATED.items()}
    extra = core.settings().get("generated_files")
    if isinstance(extra, dict):
        for name, source in extra.items():
            if isinstance(name, str) and isinstance(source, str) and name.strip():
                notes[name.strip()] = (source.strip(), False)
    hit = notes.get(rel)
    if not hit:
        return None
    source, profiles_only = hit
    if profiles_only:
        try:
            if core.profile_home().resolve() == core.root_home().resolve():
                return None   # the root home's own copy is the source
        except OSError:
            pass
    return f"{rel} is generated. Edit {source}."


# --------------------------------------------------------------------------- secrets

def secret_key(name: str) -> bool:
    """Whether a config key names a secret. ``max_tokens`` does not; ``api_key``, ``bot_token`` do."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name.strip().strip("\"'"))
    parts = [p for p in re.split(r"[^a-z0-9]+", spaced.lower()) if p]
    if not parts:
        return False
    compact = "".join(parts)
    if any(w in compact for w in SECRET_WORDS):
        return True
    return parts[-1] == "token" or (parts[-1] == "key" and len(parts) > 1) or parts[-1] in ("pat", "auth")


_PLAIN_SKIP = re.compile(r"^(?:true|false|yes|no|on|off|null|~)$", re.I)   # a number can be a PIN or key
_ENV_REF = re.compile(r"^\$\{?[A-Za-z_][A-Za-z0-9_]*\}?$")
YAML_LINE = re.compile(
    r"^(?P<pre>[ \t]*(?:-[ \t]+)?(?P<q>[\"']?)(?P<key>[^\s:\"'#][^:\"'#]*?)(?P=q)[ \t]*:[ \t]+)"
    r"(?P<val>\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'|[^\s#{}\[\]&*!|>@`'\"]\S*(?:[ \t]+[^\s#]\S*)*)"
    r"(?P<post>[ \t]*(?:#.*)?)$", re.M)
FLOW_PAIR = re.compile(
    r"[{,][ \t]*(?P<q>[\"']?)(?P<key>[^\s:\"'#,{}\[\]][^:\"'#,{}\[\]]*?)(?P=q)[ \t]*:[ \t]*"
    r"(?P<val>\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'|[^\s,{}\[\]#\"'][^,{}\[\]#\n]*?)(?=[ \t]*[,}\n])")
JSON_NUMBER = re.compile(r"\"(?P<key>(?:[^\"\\]|\\.)*)\"\s*:\s*(?P<val>-?\d[\d.eE+-]*)")
JSON_PAIR = re.compile(r"(?P<pre>\"(?P<key>(?:[^\"\\]|\\.)*)\"\s*:\s*\")(?P<val>(?:[^\"\\]|\\.)*)\"")


def _maskable(raw: str, json_inner: bool) -> bool:
    """Whether a value is worth hiding: a non-empty value that is not a boolean, null, an environment
    reference (``${OPENAI_API_KEY}``) or already a placeholder."""
    if json_inner:
        inner = raw
    elif raw[:1] in "\"'":
        inner = raw[1:-1]
    else:
        if _PLAIN_SKIP.match(raw):
            return False
        inner = raw
    inner = inner.strip()
    return bool(inner) and not _ENV_REF.match(inner) and not PLACEHOLDER.fullmatch(inner)


_PROPS = re.compile(r"^(?:[&!][^\s,\[\]{}]*\s+)+")   # an anchor (&a) or tag (!!str) before a value


def _parsed_secrets(text: str, json_file: bool) -> Optional[list[tuple[int, int, str]]]:
    """Secret values found by parsing ``text`` (YAML, which JSON also is) with the node positions the parser
    reports, so every syntax counts: block and flow mappings, quoted, plain and block scalars, lists. Under a
    secret key every string inside the value is a secret, however deeply nested. ``None`` when the text does
    not parse or no parser is installed; the caller then falls back to line matching."""
    try:
        from ruamel.yaml import YAML
        from ruamel.yaml.nodes import MappingNode, ScalarNode, SequenceNode
        docs = list(YAML(typ="safe", pure=True).compose_all(text))
    except Exception:
        return None
    spans: dict[tuple[int, int], str] = {}
    seen: set[tuple[int, bool]] = set()

    def leaf(node: "ScalarNode") -> None:
        start, end = node.start_mark.index, node.end_mark.index
        raw = text[start:end]
        props = _PROPS.match(raw)
        if props:
            start += props.end()
        while end > start and text[end - 1] in " \t\r\n":
            end -= 1                      # a block scalar's span runs to the next line; keep the newline
        raw = text[start:end]
        if node.style in ("\"", "'"):
            if not _maskable(node.value, True):
                return
            if json_file and node.style == "\"" and raw[:1] == raw[-1:] == "\"":
                start, end = start + 1, end - 1   # JSON keeps its quotes so the text stays valid JSON
        elif node.style in ("|", ">"):
            if not _maskable(node.value, True):
                return
        elif not _maskable(node.value, False):
            return
        if end > start:
            spans[(start, end)] = text[start:end]

    def walk(node, secret: bool) -> None:
        if node is None or (id(node), secret) in seen:
            return                        # an alias visits its node once per way it is reached
        seen.add((id(node), secret))
        if isinstance(node, ScalarNode):
            if secret:
                leaf(node)
        elif isinstance(node, SequenceNode):
            for item in node.value:
                walk(item, secret)
        elif isinstance(node, MappingNode):
            for k, v in node.value:
                walk(k, secret)
                walk(v, secret or (isinstance(k, ScalarNode) and secret_key(str(k.value))))

    for doc in docs:
        walk(doc, False)
    out, last = [], -1
    for (start, end), orig in sorted(spans.items()):
        if start >= last:                 # never two overlapping spans
            out.append((start, end, orig))
            last = end
    return out


def _secrets(text: str, json_file: bool) -> list[tuple[int, int, str]]:
    """``(start, end, original)`` for every secret value in ``text``, in order."""
    parsed = _parsed_secrets(text, json_file)
    if parsed is not None:
        return parsed
    out = []
    if json_file:
        for m in JSON_PAIR.finditer(text):
            if secret_key(m.group("key")) and _maskable(m.group("val"), True):
                out.append((m.start("val"), m.end("val"), m.group("val")))
        for m in JSON_NUMBER.finditer(text):
            if secret_key(m.group("key")):
                out.append((m.start("val"), m.end("val"), m.group("val")))
        out.sort()
    else:
        # A file that does not parse: match block lines and, inside flow mappings, ``key: value`` pairs.
        for pattern in (YAML_LINE, FLOW_PAIR):
            for m in pattern.finditer(text):
                if secret_key(m.group("key")) and _maskable(m.group("val"), False):
                    out.append((m.start("val"), m.end("val"), m.group("val")))
        out.sort()
        out = [hit for i, hit in enumerate(out) if i == 0 or hit[0] >= out[i - 1][1]]
    return out


def is_json(rel: str) -> bool:
    return rel.lower().endswith(".json")


def mask(text: str, rel: str) -> tuple[str, int]:
    """``text`` with each secret value replaced by ``__hidden_N__`` (N counts from 1), and how many."""
    found = _secrets(text, is_json(rel))
    pieces, pos = [], 0
    for n, (start, end, _orig) in enumerate(found, 1):
        pieces += [text[pos:start], f"__hidden_{n}__"]
        pos = end
    pieces.append(text[pos:])
    return "".join(pieces), len(found)


def unmask(new_text: str, current_text: str, rel: str) -> str:
    """``new_text`` with every placeholder put back to the value it stood for in ``current_text`` (the file
    as it is on disk, which the conflict check has already matched to what the editor opened). A placeholder
    goes back only where the result still hides it: moved into an ordinary field or a comment, it would show
    the secret on the next read, so the save is refused."""
    json_file = is_json(rel)
    originals = [orig for _s, _e, orig in _secrets(current_text, json_file)]
    pieces, restored, pos, out_len = [], [], 0, 0
    for m in PLACEHOLDER.finditer(new_text):
        n = int(m.group(1))
        if not 1 <= n <= len(originals):
            raise core.DriveError(400, f"{m.group(0)} does not stand for any value in this file; "
                                       "type the real value or reload the file")
        before = new_text[pos:m.start()]
        pieces += [before, originals[n - 1]]
        out_len += len(before)
        restored.append((out_len, out_len + len(originals[n - 1]), m.group(0)))
        out_len += len(originals[n - 1])
        pos = m.end()
    pieces.append(new_text[pos:])
    text = "".join(pieces)
    if restored:
        hidden = _secrets(text, json_file)
        for start, end, name in restored:
            if not any(s <= start and end <= e for s, e, _o in hidden):
                raise core.DriveError(400, f"{name} can only stay as the value of a secret setting; "
                                           "type the real value there or put it back where it was")
    return text


# --------------------------------------------------------------------------- validation

def parse_error(text: str, rel: str) -> Optional[str]:
    """Why ``text`` does not parse as the file type ``rel`` names, or ``None`` when it does."""
    low = rel.lower()
    if low.endswith(".json"):
        try:
            json.loads(text)
        except ValueError as exc:
            line = getattr(exc, "lineno", None)
            return f"Not valid JSON{f' (line {line})' if line else ''}: {getattr(exc, 'msg', exc)}"
        return None
    if not low.endswith((".yaml", ".yml")):
        return None
    try:
        import hermes_yaml as yaml      # the loader Hermes reads its own config with
    except ImportError:
        import yaml
    try:
        data = yaml.safe_load(text)
    except Exception as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark is not None else ""
        problem = getattr(exc, "problem", None) or str(exc).split("\n", 1)[0]
        return f"Not valid YAML{where}: {problem}"
    leaf = rel.rsplit("/", 1)[-1]
    if leaf in ("config.yaml", "profile.yaml") and data is not None and not isinstance(data, dict):
        return f"{leaf} must be a mapping of settings, not a {type(data).__name__}."
    return None


def check_write(rel: str, current_text: Optional[str], new_text: str) -> str:
    """The text to write for an edit of ``rel`` on the config drive: placeholders restored, parsed, and not a
    generated file. Raises ``DriveError`` instead of writing anything doubtful."""
    note = generated_note(rel)
    if note:
        raise core.DriveError(403, note)
    if current_text is None:
        raise core.DriveError(403, "the Hermes config drive only edits files that are already there")
    text = unmask(new_text, current_text, rel)
    problem = parse_error(text, rel)
    if problem:
        raise core.DriveError(422, problem)
    return text


def describe(rel: str) -> dict[str, Any]:
    return {"generated": generated_note(rel)}
