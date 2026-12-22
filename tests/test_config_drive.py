"""The Hermes config drive: only the profile's config files, secrets masked and preserved, saves validated."""
import json
import os
import sys

import pytest

pkg = sys.modules["advanced_drive"]
core, fsops, configdrive = pkg.core, pkg.fsops, pkg.configdrive

needs_writes = pytest.mark.skipif(not fsops.CAN_WRITE, reason="writes need POSIX dir_fd and O_NOFOLLOW")

CONFIG = """# profile config
model:
  default: some-model
  api_key: sk-live-123456   # the real one
  max_tokens: 4096
providers:
  openai:
    api_key: "quoted-secret"
    base_url: https://api.example.org/v1
  other:
    api_key: ${OTHER_API_KEY}
    token: ''
telegram:
  bot_token: 12345:abcdef
  allowed_users: [1, 2]
plugins:
  entries:
    advanced-drive:
      settings:
        roots:
          - {type: hermes-config, mode: write}
"""

JOBS = {"jobs": [{"id": "a1", "schedule": "0 5 * * *", "webhook_url": "https://hooks.example.org/x",
                  "headers": {"Authorization": "Bearer abc"}, "prompt": "hi"}]}


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A profile home with config files, secrets and things the drive must never list."""
    root = tmp_path / "hermes"
    h = root / "profiles" / "work"
    (h / "cron").mkdir(parents=True)
    (h / "plugins" / "thing").mkdir(parents=True)
    (h / "plugins" / "thing" / "node_modules" / "x").mkdir(parents=True)
    (h / "sessions").mkdir()
    (h / "config.yaml").write_text(CONFIG)
    (h / "profile.yaml").write_text("name: work\n")
    (h / "SOUL.md").write_text("# Generated soul\n")
    (h / "model-fleet-policy.yaml").write_text("models: {}\n")
    (h / ".env").write_text("OPENAI_API_KEY=sk-env\n")
    (h / "auth.json").write_text('{"token": "t"}')
    (h / "credentials.json").write_text("{}")
    (h / "MEMORY.md").write_text("private\n")
    (h / "cron" / "jobs.json").write_text(json.dumps(JOBS, indent=2))
    (h / "plugins" / "thing" / "config.yaml").write_text("level: 2\n")
    (h / "plugins" / "thing" / "node_modules" / "x" / "package.json").write_text("{}")
    (h / "sessions" / "s.json").write_text("{}")
    (root / "config.yaml").write_text("model: {}\n")
    (root / "profiles" / "other").mkdir()
    (root / "profiles" / "other" / "config.yaml").write_text("x: 1\n")
    monkeypatch.setenv("HERMES_HOME", str(h))
    conf = {"plugins": {"entries": {"advanced-drive": {"settings": {"roots": [{"type": "hermes-config", "mode": "write"}]}}}}}
    monkeypatch.setattr(core, "_profile_config", lambda: conf)
    monkeypatch.setattr(core, "_root_config", lambda: {})
    return h


def key():
    (r,) = core.roots_payload()["roots"]
    return r["key"]


def names(rel=""):
    return [e["name"] for e in core.list_dir(key(), rel, hidden=True)["entries"]]


def test_drive_is_the_active_profile_home(home):
    (r,) = core.roots_payload()["roots"]
    assert r["type"] == "hermes-config" and r["root"] == home.as_posix() and r["label"] == "Hermes config"


def test_lists_only_config_files(home):
    assert names() == ["cron", "plugins", "config.yaml", "model-fleet-policy.yaml", "profile.yaml", "SOUL.md"]
    assert names("cron") == ["jobs.json"]
    assert names("plugins/thing") == ["config.yaml"]
    for rel in ("sessions", "profiles", "plugins/thing/node_modules"):
        with pytest.raises(core.DriveError):
            core.list_dir(key(), rel)


@pytest.mark.parametrize("rel", [".env", "auth.json", "credentials.json", "MEMORY.md", "sessions/s.json",
                                 "../other/config.yaml", "../../config.yaml"])
def test_secrets_and_other_files_never_open(home, rel):
    with pytest.raises(core.DriveError) as err:
        fsops.read_text(key(), rel)
    assert err.value.status in (400, 404)


@pytest.mark.parametrize("hidden", [".env", "auth.json", "MEMORY.md", "sessions"])
def test_links_to_hidden_files_never_open(home, hidden):
    """A visible-looking name that is a link to a hidden file in the profile home is neither listed nor read."""
    (home / "cron" / "extra.yaml").symlink_to(home / hidden)
    (home / "plugins" / "thing" / "env.json").symlink_to(home / hidden)
    os.replace(home / "profile.yaml", home / "real-profile.txt")
    (home / "profile.yaml").symlink_to(home / hidden)
    assert "extra.yaml" not in names("cron")
    assert "env.json" not in names("plugins/thing")
    assert "profile.yaml" not in names()
    for rel in ("cron/extra.yaml", "plugins/thing/env.json", "profile.yaml"):
        for fn in (fsops.read_text, lambda k, r: fsops.check_text(k, r, "x: 1\n")):
            with pytest.raises(core.DriveError) as err:
                fn(key(), rel)
            assert err.value.status == 404


def test_links_between_listed_files_still_open(home):
    """A link from one listed config file to another stays readable (read-only, as links are not written)."""
    (home / "cron" / "copy.yaml").symlink_to(home / "profile.yaml")
    assert "copy.yaml" in names("cron")
    text = fsops.read_text(key(), "cron/copy.yaml")
    assert text["text"] == "name: work\n" and text["editable"] is False


def test_secret_keys():
    yes = ["api_key", "apiKey", "OPENAI_API_KEY", "bot_token", "token", "password", "client_secret",
           "private_key", "webhook_url", "Authorization", "auth", "key", "Key"]
    no = ["max_tokens", "tokenizer", "keys_dir", "base_url", "model", "author", "allowed_users", "keyboard"]
    assert [k for k in yes if not configdrive.secret_key(k)] == []
    assert [k for k in no if configdrive.secret_key(k)] == []


def test_masking_hides_values_and_keeps_the_rest(home):
    out = fsops.read_text(key(), "config.yaml")
    text = out["text"]
    for secret in ("sk-live-123456", "quoted-secret", "12345:abcdef"):
        assert secret not in text
    assert "api_key: __hidden_1__   # the real one" in text
    assert 'api_key: __hidden_2__' in text
    assert "api_key: ${OTHER_API_KEY}" in text          # an environment reference is not a secret
    assert "token: ''" in text and "max_tokens: 4096" in text
    assert out["hidden"] == 3 and out["editable"] is True


def test_masking_json(home):
    out = fsops.read_text(key(), "cron/jobs.json")
    assert "hooks.example.org" not in out["text"] and "Bearer abc" not in out["text"]
    data = json.loads(out["text"])
    assert data["jobs"][0]["webhook_url"] == "__hidden_1__" and data["jobs"][0]["prompt"] == "hi"


FLOW = """openrouter: {api_key: "sk-flow-1", region: eu}
providers: {openai: {api_key: sk-flow-2, base_url: https://x.example.org}}
plain: {name: work, token: 'sk-flow-3'}
api_keys: [sk-list-1, "sk-list-2"]
shared: &k sk-anchor-1
bot_token: *k
private_key: |
  -----BEGIN KEY-----
  sk-block-1
  -----END KEY-----
password: !!str sk-tagged-1
after: kept
loop: &l [*l]
"""
FLOW_SECRETS = ("sk-flow-1", "sk-flow-2", "sk-flow-3", "sk-list-1", "sk-list-2", "sk-anchor-1",
                "sk-block-1", "sk-tagged-1")


def test_masking_covers_every_yaml_syntax(home):
    (home / "plugins" / "thing" / "config.yaml").write_text(FLOW)
    out = fsops.read_text(key(), "plugins/thing/config.yaml")
    text = out["text"]
    assert [s for s in FLOW_SECRETS if s in text] == []
    assert "region: eu" in text and "base_url: https://x.example.org" in text and "name: work" in text
    assert "shared: &k __hidden_" in text and "bot_token: *k" in text      # the anchor stays visible
    assert "password: !!str __hidden_" in text and "\nafter: kept\n" in text
    assert configdrive.parse_error(configdrive.unmask(text, FLOW, "plugins/thing/config.yaml"),
                                   "plugins/thing/config.yaml") is None


@needs_writes
def test_flow_mapping_secrets_round_trip(home):
    (home / "plugins" / "thing" / "config.yaml").write_text(FLOW)
    opened = fsops.read_text(key(), "plugins/thing/config.yaml")
    edited = opened["text"].replace("region: eu", "region: us")
    fsops.save_text(key(), "plugins/thing/config.yaml", edited, opened["sha256"])
    assert (home / "plugins" / "thing" / "config.yaml").read_text() == FLOW.replace("region: eu", "region: us")


def test_bare_key_is_masked(home):
    """Hermes reads the API server's key from ``platforms.api_server.extra.key``, so a bare ``key`` is hidden."""
    (home / "plugins" / "thing" / "config.yaml").write_text(
        "platforms:\n  api_server:\n    extra: {key: sk-bare-1, port: 8642}\nkey: sk-bare-2\n")
    text = fsops.read_text(key(), "plugins/thing/config.yaml")["text"]
    assert "sk-bare-1" not in text and "sk-bare-2" not in text and "port: 8642" in text


def test_json_secret_lists_and_objects_masked(home):
    (home / "cron" / "keys.json").write_text(json.dumps({"api_keys": ["sk-j-1"], "auth": {"user": "u", "pass": "sk-j-2"},
                                                         "max_tokens": 5}, indent=1))
    out = fsops.read_text(key(), "cron/keys.json")
    assert "sk-j-1" not in out["text"] and "sk-j-2" not in out["text"]
    data = json.loads(out["text"])                                         # still valid JSON
    assert data["max_tokens"] == 5 and data["api_keys"] == ["__hidden_1__"]


@needs_writes
@pytest.mark.parametrize("rel,body", [("plugins/thing/config.yaml", "password: 123456\napi_key: 0x1F\npin_token: 12_34\n"
                                                                 "auth: true\ntoken: null\nmax_tokens: 99\n"),
                                      ("cron/keys.json", '{"password": 123456, "api_key": 1.5e3, "max_tokens": 99}')])
def test_numeric_secrets_masked_and_kept(home, rel, body):
    (home / rel).write_text(body)
    opened = fsops.read_text(key(), rel)
    for secret in ("123456", "0x1F", "12_34", "1.5e3"):
        assert secret not in opened["text"]
    assert "99" in opened["text"]
    if rel.endswith(".yaml"):
        assert "auth: true" in opened["text"] and "token: null" in opened["text"]
    fsops.save_text(key(), rel, opened["text"].replace("99", "98"), opened["sha256"])
    assert (home / rel).read_text() == body.replace("99", "98")


@pytest.mark.parametrize("rel,broken", [
    ("plugins/thing/config.yaml", "model: [unclosed\napi_key: |\n  sk-broken-1\ncredentials: {api_key: sk-broken-2\n"),
    ("cron/keys.json", '{"password": 123456, "api_key": "sk-broken-3",'),
])
def test_unparsable_file_is_not_opened(home, rel, broken):
    """Secrets in a file that does not parse cannot be found reliably, so the file is refused (fails closed)."""
    (home / rel).write_text(broken)
    for fn in (fsops.read_text, lambda k, r: fsops.check_text(k, r, "x: 1\n")):
        with pytest.raises(core.DriveError) as err:
            fn(key(), rel)
        assert err.value.status == 422 and "sk-broken" not in err.value.message


def test_no_parser_fails_closed(home, monkeypatch):
    (home / "plugins" / "thing" / "config.yaml").write_text("api_key: |\n  sk-block-2\n")
    monkeypatch.setitem(sys.modules, "ruamel.yaml", None)
    with pytest.raises(core.DriveError) as err:
        fsops.read_text(key(), "plugins/thing/config.yaml")
    assert err.value.status == 503


@needs_writes
def test_masked_values_round_trip(home):
    opened = fsops.read_text(key(), "config.yaml")
    edited = opened["text"].replace("default: some-model", "default: better-model")
    fsops.save_text(key(), "config.yaml", edited, opened["sha256"])
    saved = (home / "config.yaml").read_text()
    assert saved == CONFIG.replace("default: some-model", "default: better-model")
    assert "__hidden_" not in saved


@needs_writes
def test_a_typed_secret_replaces_the_old_one(home):
    opened = fsops.read_text(key(), "config.yaml")
    edited = opened["text"].replace("bot_token: __hidden_3__", "bot_token: 999:new")
    fsops.save_text(key(), "config.yaml", edited, opened["sha256"])
    saved = (home / "config.yaml").read_text()
    assert "bot_token: 999:new" in saved and "sk-live-123456" in saved and "quoted-secret" in saved


@needs_writes
def test_unknown_placeholder_refused(home):
    opened = fsops.read_text(key(), "config.yaml")
    edited = opened["text"].replace("__hidden_1__", "__hidden_9__")
    with pytest.raises(core.DriveError) as err:
        fsops.save_text(key(), "config.yaml", edited, opened["sha256"])
    assert err.value.status == 400
    assert (home / "config.yaml").read_text() == CONFIG


@needs_writes
@pytest.mark.parametrize("edit", [
    ("default: some-model", "default: __hidden_1__"),                 # into an ordinary field
    ("max_tokens: 4096", "max_tokens: 4096  # __hidden_2__"),          # into a comment
    ("allowed_users: [1, 2]", "allowed_users: [1, __hidden_3__]"),     # into a list that is not secret
])
def test_placeholder_cannot_move_out_of_a_secret_field(home, edit):
    opened = fsops.read_text(key(), "config.yaml")
    assert edit[0] in opened["text"]
    with pytest.raises(core.DriveError) as err:
        fsops.save_text(key(), "config.yaml", opened["text"].replace(*edit), opened["sha256"])
    assert err.value.status == 400
    assert (home / "config.yaml").read_text() == CONFIG
    assert fsops.check_text(key(), "config.yaml", opened["text"].replace(*edit), opened["sha256"])["valid"] is False


@needs_writes
def test_placeholder_may_move_to_another_secret_field(home):
    opened = fsops.read_text(key(), "config.yaml")
    edited = opened["text"].replace("  max_tokens: 4096", "  max_tokens: 4096\n  backup_api_key: __hidden_1__")
    fsops.save_text(key(), "config.yaml", edited, opened["sha256"])
    saved = (home / "config.yaml").read_text()
    assert "backup_api_key: sk-live-123456" in saved
    assert "sk-live" not in fsops.read_text(key(), "config.yaml")["text"]


@needs_writes
def test_alias_of_a_generated_file_is_not_written(home):
    """A visible link to a generated file opens read-only, names the generated file's source, and a save
    through it is refused before anything is written (links are never written through)."""
    (home / "plugins" / "thing" / "alias.yaml").symlink_to(home / "model-fleet-policy.yaml")
    opened = fsops.read_text(key(), "plugins/thing/alias.yaml")
    assert opened["editable"] is False and "model-fleet-policy.yaml is generated" in opened["readonly_reason"]
    with pytest.raises(core.DriveError) as err:
        fsops.save_text(key(), "plugins/thing/alias.yaml", "models: {x: 1}\n", opened["sha256"])
    assert err.value.status in (400, 403)
    assert (home / "model-fleet-policy.yaml").read_text() == "models: {}\n"
    assert (home / "plugins" / "thing" / "alias.yaml").is_symlink()


@needs_writes
def test_json_round_trip(home):
    opened = fsops.read_text(key(), "cron/jobs.json")
    edited = opened["text"].replace('"hi"', '"hello"')
    fsops.save_text(key(), "cron/jobs.json", edited, opened["sha256"])
    data = json.loads((home / "cron" / "jobs.json").read_text())
    assert data["jobs"][0]["prompt"] == "hello"
    assert data["jobs"][0]["webhook_url"] == "https://hooks.example.org/x"
    assert data["jobs"][0]["headers"]["Authorization"] == "Bearer abc"


@needs_writes
@pytest.mark.parametrize("rel,bad", [("config.yaml", "model: [unclosed\n"), ("config.yaml", "- just\n- a list\n"),
                                     ("cron/jobs.json", '{"jobs": [}'), ("profile.yaml", "a: b: c\n")])
def test_invalid_yaml_and_json_refused(home, rel, bad):
    before = (home / rel).read_bytes()
    opened = fsops.read_text(key(), rel)
    with pytest.raises(core.DriveError) as err:
        fsops.save_text(key(), rel, bad, opened["sha256"])
    assert err.value.status == 422
    assert (home / rel).read_bytes() == before
    check = fsops.check_text(key(), rel, bad, opened["sha256"])
    assert check["valid"] is False and check["blocking"] is True


@needs_writes
def test_check_diff_stays_masked(home):
    opened = fsops.read_text(key(), "config.yaml")
    edited = opened["text"].replace("max_tokens: 4096", "max_tokens: 8192")
    out = fsops.check_text(key(), "config.yaml", edited, opened["sha256"])
    assert out["valid"] is True and "+  max_tokens: 8192" in out["diff"]
    assert "sk-live" not in out["diff"] and "quoted-secret" not in out["diff"]


@needs_writes
def test_conflict_diff_stays_masked(home):
    opened = fsops.read_text(key(), "config.yaml")
    (home / "config.yaml").write_text(CONFIG.replace("max_tokens: 4096", "max_tokens: 1"))
    with pytest.raises(fsops.Conflict) as err:
        fsops.save_text(key(), "config.yaml", opened["text"], opened["sha256"])
    assert "max_tokens: 1" in err.value.diff and "sk-live" not in err.value.diff


@needs_writes
def test_generated_files_are_read_only(home):
    soul = fsops.read_text(key(), "SOUL.md")
    assert soul["editable"] is False and "generated" in soul["readonly_reason"]
    fleet = fsops.read_text(key(), "model-fleet-policy.yaml")
    assert fleet["editable"] is False and "root home's model-fleet-policy.yaml" in fleet["readonly_reason"]
    with pytest.raises(core.DriveError) as err:
        fsops.save_text(key(), "SOUL.md", "# mine\n", soul["sha256"])
    assert err.value.status == 403
    assert (home / "SOUL.md").read_text() == "# Generated soul\n"


def test_root_home_fleet_policy_is_the_source(home, monkeypatch):
    root = home.parent.parent
    (root / "model-fleet-policy.yaml").write_text("models: {}\n")
    monkeypatch.setenv("HERMES_HOME", str(root))
    assert configdrive.generated_note("model-fleet-policy.yaml") is None
    assert configdrive.generated_note("SOUL.md")


@needs_writes
def test_config_drive_only_edits_in_place(home):
    k = key()
    for fn, args in [(fsops.delete, (k, "profile.yaml")), (fsops.move, (k, "profile.yaml", "p.yaml")),
                     (fsops.copy, (k, "profile.yaml", "p.yaml")), (fsops.make_folder, (k, "new")),
                     (fsops.save_text, (k, "new.yaml", "a: 1\n", None, True)),
                     (fsops.upload, (k, "", "x.yaml", "YTogMQo="))]:
        with pytest.raises(core.DriveError) as err:
            fn(*args)
        assert err.value.status == 403, fn.__name__
    assert sorted(p.name for p in home.iterdir() if p.is_file())[:3] == [".env", "MEMORY.md", "SOUL.md"]


@needs_writes
def test_config_drive_cannot_write_hidden_files(home):
    with pytest.raises(core.DriveError):
        fsops.save_text(key(), ".env", "OPENAI_API_KEY=x\n", fsops.sha256(b"OPENAI_API_KEY=sk-env\n"))
    assert (home / ".env").read_text() == "OPENAI_API_KEY=sk-env\n"


def test_config_drive_read_mode_by_default(home, monkeypatch):
    conf = {"plugins": {"entries": {"advanced-drive": {"settings": {"roots": [{"type": "config"}]}}}}}
    monkeypatch.setattr(core, "_profile_config", lambda: conf)
    (r,) = core.roots_payload()["roots"]
    assert r["mode"] == "read" and r["type"] == "hermes-config"
    assert fsops.read_text(r["key"], "config.yaml")["editable"] is False


def test_never_calls_save_config(home, monkeypatch):
    import hermes_cli.config as hc

    def forbidden(*a, **k):
        raise AssertionError("save_config must not be called")
    monkeypatch.setattr(hc, "save_config", forbidden, raising=False)
    if fsops.CAN_WRITE:
        opened = fsops.read_text(key(), "profile.yaml")
        fsops.save_text(key(), "profile.yaml", "name: work2\n", opened["sha256"])
        assert (home / "profile.yaml").read_text() == "name: work2\n"


@pytest.mark.parametrize("name", ["webhook_subscriptions.json", "honcho.json", "mem0.json", "teams_pipeline_store.json",
                                  "gateway-connections.json", "gateway-connection.json", "Honcho.JSON", "mem0.bak.json",
                                  "auth.backup.json"])
def test_hermes_credential_stores_are_neither_listed_nor_opened(home, name):
    (home / name).write_text('{"k": "v"}')
    (home / "plugins" / "thing" / name).write_text('{"k": "v"}')
    assert name not in names() and name not in names("plugins/thing")
    for rel in (name, f"plugins/thing/{name}"):
        with pytest.raises(core.DriveError) as err:
            fsops.read_text(key(), rel)
        assert err.value.status == 404


def test_ordinary_config_names_stay_listed(home):
    for name in ("gateway.json", "mcp.json", "channel_aliases.json"):
        (home / name).write_text("{}")
        assert name in names()


@pytest.mark.parametrize("kind", ["files", "vault"])
@pytest.mark.parametrize("where", ["home", "root", "above", "link"])
def test_a_drive_holding_the_hermes_home_is_refused(home, tmp_path, monkeypatch, kind, where):
    link = tmp_path / "link"
    link.symlink_to(home)
    path = {"home": home, "root": home.parent.parent, "above": tmp_path, "link": link}[where]
    conf = {"plugins": {"entries": {"advanced-drive": {"settings": {"roots": [
        {"type": kind, "label": "Wide", "path": path.as_posix()}]}}}}}
    monkeypatch.setattr(core, "_profile_config", lambda: conf)
    for call in (lambda: core.list_dir("wide"), lambda: core.root_status("wide"), lambda: fsops.read_text("wide", ".env"),
                 lambda: core.search("wide", "x")):
        with pytest.raises(core.DriveError) as err:
            call()
        assert err.value.status == 403


def test_a_folder_inside_the_hermes_home_is_still_a_drive(home, monkeypatch):
    conf = {"plugins": {"entries": {"advanced-drive": {"settings": {"roots": [
        {"label": "Cron", "path": (home / "cron").as_posix()}]}}}}}
    monkeypatch.setattr(core, "_profile_config", lambda: conf)
    assert [e["name"] for e in core.list_dir("cron")["entries"]] == ["jobs.json"]
