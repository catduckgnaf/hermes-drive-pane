"""The public tree carries no site-specific drives, hosts or addresses: drives are the operator's own settings."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
core = sys.modules["advanced_drive"].core

SITE_SPECIFIC = re.compile(
    r"(?:/" + "home/[^\\s]+|/" + "mnt/[^\\s]+|"
    r"(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3})",
    re.I,
)


def test_pattern_catches_what_it_should():
    assert SITE_SPECIFIC.search("/" + "home/operator/files")
    assert SITE_SPECIFIC.search("/" + "mnt/example")
    assert SITE_SPECIFIC.search("192.168" + ".0.1")


def test_no_built_in_drives():
    meta = core.yaml_load(ROOT / "plugin.yaml")
    assert meta["config_schema"]["roots"]["default"] == []
    assert core.DEFAULTS["roots"] == []


def test_public_files_are_generic():
    for rel in ("README.md", "CHANGELOG.md", "plugin.yaml", "core.py", "fsops.py", "configdrive.py", "vault.py",
                "dashboard/plugin_api.py",
                "desktop/plugin.src.js", "tools/make_screenshot.py", "tools/make_banner.py"):
        assert SITE_SPECIFIC.search((ROOT / rel).read_text(encoding="utf-8")) is None, rel


def test_bundle_is_generic():
    bundle = (ROOT / "desktop/plugin.js").read_text(encoding="utf-8")
    bundle = re.sub(r"(?m)^\s*// node_modules/[^\n]*", "", bundle)
    bundle = re.sub(r"(?m)^\s*// 10\.4\.6\.2[^\n]*", "", bundle)  # a vendor's version comment
    assert SITE_SPECIFIC.search(bundle) is None
