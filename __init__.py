"""advanced-drive: your drives as their own page in Hermes Desktop.

The page (``desktop/plugin.js``, route ``/advanced-drive``) talks to ``dashboard/plugin_api.py``, which hands the
work to ``core.py`` (settings, listings, previews), ``fsops.py`` (writes, only on drives set to ``mode: write``),
``vault.py`` (Obsidian notes) and ``configdrive.py`` (the profile's own config files). The agent half registers
nothing: no tools, no hooks, no commands.
"""


def register(ctx):
    return None
