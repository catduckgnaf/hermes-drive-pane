"""Render assets/screenshot.png: the Drive page in Hermes Desktop with sample data (no real drives), headless Edge.

Usage: python tools/make_screenshot.py
"""
import os, pathlib, subprocess, tempfile

REPO = pathlib.Path(__file__).resolve().parents[1]
EDGE = os.environ.get("EDGE", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
W, H = 1600, 860

DRIVES = [("Google Drive", "/srv/google-drive", True, "ok", "write"), ("Garden", "/srv/notes/Garden", True, "ok", "vault · read"),
          ("Hermes config", "/srv/hermes/profiles/work", True, "ok", "config · write"),
          ("Backups", "/srv/backups", False, "missing", "read")]
TOP = [("d", "Clients", "", ""), ("d", "Photos", "", ""), ("d", "Taxes", "", ""),
       ("f", "Lease final.pdf", "2.4 MB", "2 hr. ago"), ("f", "Budget 2026.xlsx", "88 KB", "yesterday"),
       ("f", "Notes.md", "4 KB", "12/02/2026")]
BOTTOM = [("d", "beds", "", ""), ("d", "plants", "", ""), ("f", "index.md", "1 KB", "3 days ago"),
          ("f", "Seed order.md", "2 KB", "12/01/2026")]
CONFIG = """# work profile
model:
  default: sample-model
  api_key: <span class=hid>__hidden_1__</span>
  max_tokens: <span class=ed>8192</span>
telegram:
  bot_token: <span class=hid>__hidden_2__</span>
  allowed_users: [1001]
plugins:
  entries:
    advanced-drive:
      settings:
        roots:
          - {label: Google Drive, path: /srv/google-drive, mode: write}
          - {label: Garden, type: vault, path: /srv/notes/Garden}
          - {type: hermes-config, mode: write}
        trash_days: 30"""


def rows(items, sel=None):
    out = ['<div class="row head"><span></span><span>Name</span><span class="n">Size</span><span class="n">Modified</span></div>']
    for kind, name, size, when in items:
        ico = {"d": "&#9656;", "f": "&middot;", "l": "&#8618;"}[kind]
        cls = "row" + (" sel" if name == sel else "") + (" dim" if kind == "l" else "")
        out.append(f'<div class="{cls}"><span class="i {kind}">{ico}</span><span>{name}</span>'
                   f'<span class="n">{size}</span><span class="n">{when}</span></div>')
    return "".join(out)


rail = "".join(
    f'<div class="drv{" on" if on else ""}"><span class="cb">{"&#10003;" if on else ""}</span><div>'
    f'<div class="lb"><span class="dot {st}"></span>{label}<span class="md{" w" if "write" in mode else ""}">{mode}</span></div>'
    f'<div class="pt">{path}</div></div></div>'
    for label, path, on, st, mode in DRIVES)

HTML = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{width:{W}px;height:{H}px;background:#0d0d10;color:#e8e6ef;font-family:'Segoe UI Variable Text','Segoe UI',sans-serif;font-size:13.5px;display:flex}}
.side{{width:166px;border-right:1px solid #1e1e24;padding:22px 0 0 0}}
.brand{{font-family:Bahnschrift,'Segoe UI';font-weight:600;font-stretch:condensed;font-size:21px;padding:0 0 22px 10px}}
.nav div{{padding:9px 10px;font-size:15px;color:#d9d7e0}}
.nav hr{{border:0;border-top:1px solid #26262d;margin:10px 20px 10px 0}}
.nav .on{{background:#1c1c22;border-radius:8px;margin-right:12px;color:#fff;font-weight:600}}
.rail{{width:232px;border-right:1px solid #1e1e24;display:flex;flex-direction:column}}
.rail h2{{font-size:15px;padding:16px 14px 8px}}
.drv{{display:flex;gap:8px;padding:7px 8px;margin:0 8px;border-radius:7px}}
.drv.on{{background:#17171c}}
.cb{{width:14px;height:14px;margin-top:2px;border-radius:4px;border:1px solid #44444e;font-size:10px;display:flex;align-items:center;justify-content:center}}
.on .cb{{background:#d9a441;border-color:#d9a441;color:#0d0d10}}
.lb{{font-weight:600;display:flex;align-items:center;gap:6px}}
.pt{{font-size:11px;color:#8d8b98;margin-top:2px}}
.dot{{width:6px;height:6px;border-radius:50%}}.dot.ok{{background:#3fa66a}}.dot.missing{{background:#d9534f}}
.foot{{margin-top:auto;border-top:1px solid #1e1e24;padding:10px 14px 14px;font-size:11px;color:#77757f}}
.main{{flex:1;display:flex;flex-direction:column}}
.sec{{display:flex;flex-direction:column;overflow:hidden}}
.sh{{display:flex;align-items:center;gap:8px;padding:8px 14px;border-bottom:1px solid #1e1e24}}
.cr{{flex:1;font-size:12.5px;color:#a9a7b4}}.cr b{{color:#fff}}
.flt{{width:150px;border:1px solid #2a2a32;border-radius:6px;padding:3px 8px;font-size:12px;color:#77757f}}
.tg{{color:#77757f;font-size:12px}}
.row{{display:grid;grid-template-columns:18px 1fr 84px 110px;gap:8px;padding:4px 14px}}
.row.head{{color:#77757f;font-size:11px;padding-top:6px}}
.row.sel{{background:#1c1c22;box-shadow:inset 2px 0 0 #d9a441}}
.row.dim{{opacity:.5}}
.i{{text-align:center;color:#77757f}}.i.d{{color:#d9a441}}
.n{{text-align:right;color:#9a98a6;font-size:11.5px}}
.sel-bar{{display:flex;align-items:center;gap:6px;border-top:1px solid #1e1e24;padding:6px 14px;font-size:12.5px}}
.sp{{flex:1;color:#8d8b98;font-family:Consolas,monospace;font-size:11.5px}}
.b{{padding:3px 9px;color:#c9c7d3;font-weight:600}}.b.o{{border:1px solid #34343d;border-radius:5px;color:#fff}}
.dv{{height:7px;display:flex;align-items:center}}.dv div{{height:1px;width:100%;background:#26262d}}
.md{{white-space:nowrap;font-size:10px;font-weight:500;padding:0 5px;border-radius:4px;border:1px solid #34343d;color:#8d8b98}}.md.w{{color:#d9a441;border-color:#d9a441}}
.tl{{font-size:11.5px;color:#c9c7d3;padding:2px 6px}}
.work{{flex:1;display:flex;min-width:0}}
.prev{{width:560px;border-left:1px solid #1e1e24;display:flex;flex-direction:column}}
.ph{{display:flex;align-items:center;gap:8px;padding:8px 14px;border-bottom:1px solid #1e1e24}}.ph strong{{flex:1;font-size:12.5px}}
.bn{{padding:6px 14px;font-size:12px;color:#a9a7b4;background:#17171c;border-bottom:1px solid #1e1e24}}
.code{{margin:0;padding:12px 14px;font:12.5px/1.6 Consolas,monospace;white-space:pre;color:#d9d7e0}}
.code .hid{{color:#d9a441}}.code .ed{{background:#23301f;color:#bfe3a8;border-radius:3px;padding:0 2px}}
</style></head><body>
<div class="side"><div class="brand">Hermes Agent</div><div class="nav">
<div>Chats</div><div>Agents</div><div>Connections</div><div>Hermes Market</div><div>Library</div><div>Routines</div><hr>
<div>Kanban</div><div>Advanced Inbox 2</div><div>GitHub 5</div><div class="on">Drive</div></div></div>
<div class="rail"><h2>Drives</h2>{rail}<div class="foot">Show all drives</div></div>
<div class="main"><div class="work"><div style="flex:1;display:flex;flex-direction:column;min-width:0">
 <div class="sec" style="flex:1.1 1 0"><div class="sh"><div class="cr"><b>Google Drive</b> / Clients / 2026</div><span class="md w">write</span><span class="tl">+ File</span><span class="tl">+ Folder</span><span class="tl">Upload</span><span class="tl">Trash</span><span class="flt">Filter</span><span class="tg">.*</span><span class="tg">&#8635;</span></div>
  <div style="flex:1">{rows(TOP, "Lease final.pdf")}</div>
  <div class="sel-bar"><span class="sp">/srv/google-drive/Clients/2026/Lease final.pdf</span><span class="b">Open on this computer</span><span class="b o">Insert in chat</span><span class="b">Rename</span><span class="b">Delete</span></div></div>
 <div class="dv"><div></div></div>
 <div class="sec" style="flex:.9 1 0"><div class="sh"><div class="cr"><b>Garden</b></div><span class="md">vault · read</span><span class="flt">Filter or search</span><span class="tg">.*</span><span class="tg">&#8635;</span></div>
  <div>{rows(BOTTOM)}</div></div>
 <div class="dv"><div></div></div>
 <div class="sec"><div class="sh"><div class="cr">&#9656; <b>Hermes config</b></div><span class="md w">config · write</span></div></div></div>
 <div class="prev"><div class="ph"><strong>config.yaml</strong><span class="b o">Save</span><span class="b">Done</span><span class="b">Close</span></div>
  <div class="bn">2 secret values are hidden as __hidden_N__. Leave a placeholder as it is to keep its value, or type a new value to replace it.</div>
  <pre class="code">{CONFIG}</pre></div>
</div></div></body></html>"""

html = pathlib.Path(tempfile.mkdtemp(prefix="shot-")) / "page.html"
html.write_text(HTML, encoding="utf-8")
dest = REPO / "assets" / "screenshot.png"
dest.parent.mkdir(exist_ok=True)
subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
                f"--screenshot={dest}", f"--window-size={W},{H}", html.as_uri()], check=True,
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print(dest)
