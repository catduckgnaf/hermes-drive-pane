"""Vault drives. The first part is Advanced Vault's own reader tests, run unchanged against the ported reader
(``vault.py``), so a vault drive renders the same notes Advanced Vault does. The rest checks the drive side."""
import os
import sys
from pathlib import Path

import pytest

core = sys.modules["advanced_drive"].vault      # the ported reader, under the name the Vault tests use
drive = sys.modules["advanced_drive"].core

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000000000200015e2c5d0e0000000049454e44ae426082")


def write(root: Path, rel: str, text: str = "") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def vault_dir(tmp_path):
    """``Garden`` is an Obsidian vault; the viewer's root is its ``Wiki`` folder, as with WIKI_PATH."""
    garden = tmp_path / "Garden"
    (garden / ".obsidian").mkdir(parents=True)
    (garden / ".obsidian" / "app.json").write_text("{}")
    root = garden / "Wiki"
    write(root, "index.md", "---\ntitle: Home\ntags: [garden, plants]\ncreated: 2026-01-02\n---\n"
                            "# Welcome\n\nSee [[Tomatoes]] and [[beds/Raised beds|the beds]].\n")
    write(root, "plants/Tomatoes.md", "# Tomatoes\n\nGrow in [[Raised beds#Soil]]. Water daily.\n\n![[tomato.png]]\n")
    write(root, "beds/Raised beds.md", "## Soil\n\nCompost. Back to [[index]].\n")
    write(root, "plants/Basil.md", "Basil likes [Tomatoes](Tomatoes.md) and `[[not a link]]`.\n")
    (root / "plants" / "tomato.png").write_bytes(PNG)
    write(root, "raw/clip.md", "raw clipping about tomatoes\n")
    write(root, ".trash/old.md", "deleted tomatoes\n")
    write(tmp_path / "outside", "secret.md", "outside the vault\n")
    return root


@pytest.fixture
def vault(vault_dir):
    return core.Vault(str(vault_dir))


# --------------------------------------------------------------------------- confinement

@pytest.mark.parametrize("bad", ["../outside/secret.md", "/etc/passwd", "C:/Windows/win.ini", "plants/../../x.md",
                                 "plants\\Tomatoes.md", ".obsidian/app.json", ".trash/old.md", "", "plants//Basil.md",
                                 "./index.md", "file:///etc/passwd", "a\x00b.md"])
def test_resolve_refuses_paths_outside_or_hidden(vault, bad):
    with pytest.raises(core.VaultError):
        vault.resolve(bad)


def test_resolve_refuses_symlinks_out_of_the_vault(vault, vault_dir, tmp_path):
    link = vault_dir / "escape.md"
    try:
        link.symlink_to(tmp_path / "outside" / "secret.md")
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")
    with pytest.raises(core.VaultError):
        vault.resolve("escape.md")
    assert "escape.md" not in vault.files()
    inside = vault_dir / "alias.md"
    inside.symlink_to(vault_dir / "index.md")
    assert vault.resolve("alias.md") == (vault_dir / "index.md").resolve()


def test_symlink_to_a_hidden_or_ignored_target_is_not_listed_read_or_searched(vault_dir):
    write(vault_dir, ".private/secret.md", "hidden zebra content\n")
    try:
        (vault_dir / "public.md").symlink_to(vault_dir / ".private" / "secret.md")
        (vault_dir / "clip-link.md").symlink_to(vault_dir / "raw" / "clip.md")
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")
    v = core.Vault(str(vault_dir), ignore=["raw"])
    assert "public.md" not in v.files()
    assert "clip-link.md" not in v.files()
    for rel in ("public.md", "clip-link.md"):
        with pytest.raises(core.VaultError):
            v.resolve(rel)
    assert "index.md" in v.files()


def test_search_applies_every_query_word(vault_dir):
    write(vault_dir, "long.md", "one two three four five six seven eight nine\n")
    write(vault_dir, "short.md", "one two three four five six seven eight\n")
    v = core.Vault(str(vault_dir))
    found = [r["path"] for r in v.search("one two three four five six seven eight nine")["results"]]
    assert found == ["long.md"]


def test_relative_markdown_links_resolve_from_the_source_folder(vault_dir):
    write(vault_dir, "B.md", "root B\n")
    write(vault_dir, "folder/B.md", "folder B\n")
    write(vault_dir, "folder/A.md", "[md](B.md) and [[B]]\n")
    v = core.Vault(str(vault_dir))
    assert v.link_target("B.md", "folder/A.md", relative=True) == "folder/B.md"
    assert v.link_target("B", "folder/A.md") == "B.md"      # a wikilink keeps the vault-root first order
    paths: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("t") == "wikilink":
                paths.append(node["path"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(v.note("folder/A.md")["blocks"])
    assert paths == ["folder/B.md", "B.md"]     # the Markdown link goes beside the note, the wikilink to the root
    assert [b["path"] for b in v.backlinks("folder/B.md")] == ["folder/A.md"]
    write(vault_dir, "other/missing.md", "elsewhere\n")
    v = core.Vault(str(vault_dir))   # a Vault caches its file list, so read the new note with a fresh one
    assert v.link_target("missing.md", "folder/A.md", relative=True) is None   # no name-match fallback
    assert v.link_target("missing", "folder/A.md") == "other/missing.md"       # wikilinks still match by name


def test_directory_symlinks_are_not_followed(vault, vault_dir, tmp_path):
    try:
        (vault_dir / "elsewhere").symlink_to(tmp_path / "outside", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")
    assert not any(f.startswith("elsewhere/") for f in vault.files())


def test_ignore_patterns_hide_and_refuse(vault_dir):
    v = core.Vault(str(vault_dir), ignore=["raw"])
    assert "raw/clip.md" not in v.files()
    with pytest.raises(core.VaultError):
        v.resolve("raw/clip.md")


def test_missing_vault_is_a_vault_error(tmp_path):
    with pytest.raises(core.VaultError):
        core.Vault(str(tmp_path / "nope"))


# --------------------------------------------------------------------------- tree, links, notes

def test_tree_folders_first_and_hidden_left_out(vault):
    tree = vault.tree()
    names = [n["name"] for n in tree["children"]]
    assert names[:3] == ["beds", "plants", "raw"] and "index.md" in names
    assert ".obsidian" not in names and ".trash" not in names
    plants = next(n for n in tree["children"] if n["name"] == "plants")
    kinds = {n["name"]: n["type"] for n in plants["children"]}
    assert kinds == {"Basil.md": "note", "Tomatoes.md": "note", "tomato.png": "image"}


def test_wikilinks_resolve_like_obsidian(vault):
    assert vault.link_target("Tomatoes", "index.md") == "plants/Tomatoes.md"
    assert vault.link_target("beds/Raised beds", "index.md") == "beds/Raised beds.md"
    assert vault.link_target("Raised beds#Soil", "plants/Tomatoes.md") == "beds/Raised beds.md"
    assert vault.link_target("tomato.png", "plants/Tomatoes.md") == "plants/tomato.png"
    assert vault.link_target("Tomatoes.md", "plants/Basil.md") == "plants/Tomatoes.md"
    assert vault.link_target("../index.md", "plants/Basil.md") == "index.md"
    assert vault.link_target("../../outside/secret", "plants/Basil.md") is None
    assert vault.link_target("Nowhere", "index.md") is None


def test_note_has_properties_blocks_backlinks_and_obsidian_link(vault):
    note = vault.note("plants/Tomatoes.md")
    assert note["title"] == "Tomatoes"
    assert note["blocks"][0] == {"t": "h", "level": 1, "id": "tomatoes", "c": [{"t": "text", "v": "Tomatoes"}]}
    link = next(n for n in note["blocks"][1]["c"] if n["t"] == "wikilink")
    assert link["path"] == "beds/Raised beds.md" and link["anchor"] == "soil"
    image = note["blocks"][2]["c"][0]
    assert image["t"] == "image" and image["path"] == "plants/tomato.png"
    assert [b["path"] for b in note["backlinks"]] == ["plants/Basil.md", "index.md"]
    assert note["obsidian_url"] == "obsidian://open?vault=Garden&file=Wiki%2Fplants%2FTomatoes"

    home = vault.note("index.md")
    assert home["frontmatter"]["tags"] == ["garden", "plants"]
    assert home["frontmatter"]["created"] == "2026-01-02"  # dates come back as strings
    assert [b["path"] for b in home["backlinks"]] == ["beds/Raised beds.md"]


def test_no_obsidian_folder_means_no_obsidian_link(tmp_path):
    write(tmp_path / "Plain", "a.md", "x")
    v = core.Vault(str(tmp_path / "Plain"))
    assert v.obsidian_name is None and v.note("a.md")["obsidian_url"] is None


def test_links_inside_code_are_not_backlinks(vault):
    assert core.raw_links("x `[[a]]`\n```\n[[b]]\n```\n[[c]] [d](d.md) [e](https://e.org)") == ["c", "d.md"]


def test_note_refuses_non_notes_and_images_come_back_as_data_urls(vault):
    with pytest.raises(core.VaultError):
        vault.note("plants/tomato.png")
    img = vault.image("plants/tomato.png")
    assert img["mime"] == "image/png" and img["data_url"].startswith("data:image/png;base64,")
    with pytest.raises(core.VaultError):
        vault.image("index.md")


def test_search_matches_names_then_text(vault):
    out = vault.search("tomatoes")
    paths = [r["path"] for r in out["results"]]
    assert paths[0] == "plants/Tomatoes.md"
    assert {"raw/clip.md", "index.md", "plants/Basil.md"} <= set(paths)  # [[Tomatoes]] is text too
    assert all(".trash" not in p for p in paths)
    assert vault.search("x")["results"] == []
    assert vault.search("compost daily")["results"] == []
    assert [r["path"] for r in vault.search("compost")["results"]] == ["beds/Raised beds.md"]


def test_vault_never_writes(vault, vault_dir):
    before = {p: p.stat().st_mtime_ns for p in vault_dir.rglob("*")}
    vault.tree(), vault.note("index.md"), vault.search("tomatoes"), vault.image("plants/tomato.png")
    assert {p: p.stat().st_mtime_ns for p in vault_dir.rglob("*")} == before


# --------------------------------------------------------------------------- rendering

def render(vault, text, source="index.md"):
    return core.Renderer(vault, source).blocks(text)


def test_render_lists_tasks_and_nesting(vault):
    blocks = render(vault, "- [ ] one\n- [x] two\n    - nested\n1. first\n2. second\n")
    tasks = blocks[0]
    assert tasks["t"] == "list" and not tasks["ordered"]
    assert [i["task"] for i in tasks["items"]] == [False, True]
    assert tasks["items"][1]["c"][1]["t"] == "list"
    assert blocks[1]["ordered"] and len(blocks[1]["items"]) == 2


def test_render_callout_quote_table_code_and_hr(vault):
    blocks = render(vault, "> [!warning]- Careful\n> body\n\n> plain\n\n| a | b |\n|:--|--:|\n| 1 | 2 |\n\n"
                           "```python\nprint('[[x]]')\n```\n\n---\n%% hidden %%\n")
    assert blocks[0]["t"] == "callout" and blocks[0]["kind"] == "warning" and blocks[0]["folded"]
    assert blocks[1]["t"] == "quote"
    assert blocks[2]["t"] == "table" and blocks[2]["align"] == ["left", "right"] and len(blocks[2]["rows"]) == 1
    assert blocks[3] == {"t": "code", "lang": "python", "text": "print('[[x]]')"}
    assert blocks[4] == {"t": "hr"}
    assert len(blocks) == 5


def test_render_inlines(vault):
    c = render(vault, "**bold** *it* ~~gone~~ ==hi== `code` #tag/sub [site](https://example.org) "
                      "![remote](https://example.org/x.png) [bad](javascript:alert(1)) [[Missing]]")[0]["c"]
    kinds = [n["t"] for n in c if n["t"] != "text"]
    assert kinds == ["b", "i", "s", "mark", "code", "tag", "link", "link", "wikilink"]
    assert next(n for n in c if n["t"] == "tag")["v"] == "tag/sub"
    remote = [n for n in c if n["t"] == "link"][1]
    assert remote["href"] == "https://example.org/x.png"  # remote images are links, never fetched
    assert any(n["t"] == "text" and "bad" in n["v"] for n in c)  # javascript: links become plain text
    assert c[-1]["missing"] is True


def test_render_embeds_notes_as_links(vault):
    node = render(vault, "![[Tomatoes]]")[0]["c"][0]
    assert node == {"t": "embed", "path": "plants/Tomatoes.md", "kind": "note", "target": "Tomatoes", "missing": False}


def test_frontmatter_without_yaml_loader():
    assert core._simple_yaml("a: 1\ntags:\n  - x\n  - y\nc: [p, q]") == {"a": "1", "tags": ["x", "y"], "c": ["p", "q"]}


# --------------------------------------------------------------------------- the vault as a drive

@pytest.fixture
def vault_drive(vault_dir, monkeypatch):
    conf = {"plugins": {"entries": {"advanced-drive": {"settings": {"roots": [
        {"label": "Garden", "type": "vault", "path": vault_dir.as_posix(), "ignore": ["raw"]},
        {"label": "Plain", "path": vault_dir.as_posix()}]}}}}}
    monkeypatch.setattr(drive, "_profile_config", lambda: conf)
    monkeypatch.setattr(drive, "_root_config", lambda: {})
    return conf


def test_vault_drive_renders_the_same_note_as_the_reader(vault_drive, vault_dir):
    expected = core.Vault(str(vault_dir), ignore=["raw"]).note("plants/Tomatoes.md")
    got = drive.note("garden", "plants/Tomatoes.md")
    assert got["root"] == "garden"
    assert {k: v for k, v in got.items() if k != "root"} == expected
    assert [b["path"] for b in got["backlinks"]] == ["plants/Basil.md", "index.md"]


def test_vault_drive_payload_and_ignore(vault_drive):
    roots = {r["key"]: r for r in drive.roots_payload()["roots"]}
    assert roots["garden"]["type"] == "vault" and roots["garden"]["mode"] == "read"
    assert roots["plain"]["type"] == "files"
    assert "raw" not in [e["name"] for e in drive.list_dir("garden")["entries"]]
    assert "raw" in [e["name"] for e in drive.list_dir("plain")["entries"]]
    with pytest.raises(drive.DriveError):
        drive.note("garden", "raw/clip.md")


def test_vault_drive_search_image_and_links(vault_drive):
    assert drive.search("garden", "compost")["results"][0]["path"] == "beds/Raised beds.md"
    assert drive.image("garden", "plants/tomato.png")["mime"] == "image/png"
    assert drive.resolve_link("garden", "Tomatoes", "index.md")["path"] == "plants/Tomatoes.md"


def test_notes_render_on_vault_drives_only(vault_drive):
    with pytest.raises(drive.DriveError) as err:
        drive.note("plain", "index.md")
    assert err.value.status == 415


@pytest.mark.parametrize("bad", ["../outside/secret.md", ".obsidian/app.json", ".trash/old.md"])
def test_vault_drive_refuses_paths_outside_or_hidden(vault_drive, bad):
    with pytest.raises(drive.DriveError):
        drive.note("garden", bad)


def test_vault_drive_defaults_to_wiki_path(vault_dir, monkeypatch):
    conf = {"plugins": {"entries": {"advanced-drive": {"settings": {"roots": [{"type": "vault"}]}}}}}
    monkeypatch.setattr(drive, "_profile_config", lambda: conf)
    monkeypatch.setattr(drive, "active_wiki_path", lambda: vault_dir.as_posix())
    (r,) = drive.config()[0]
    assert r.kind == "vault" and r.path.as_posix() == vault_dir.as_posix() and r.mode == "read"
    monkeypatch.setattr(drive, "active_wiki_path", lambda: "")
    assert drive.config()[0] == []
