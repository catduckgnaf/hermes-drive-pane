"""advanced-drive: your drives as their own page in Hermes Desktop.

The page (``desktop/plugin.js``, route ``/advanced-drive``) lists folders through ``dashboard/plugin_api.py``,
which hands the work to ``core.py``. The agent half registers nothing: no tools, no hooks, no commands.
"""


def register(ctx):
    return None
