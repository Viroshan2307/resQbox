"""Draw docs/images/wokwi-wiring.png from firmware/wokwi/diagram.json, with the real Wokwi part
artwork, so the picture always matches the simulator wiring.

Needs (once):
    npm pack @wokwi/elements           -> unpack, pass --elements <dir>/package/dist/wokwi-elements.bundle.js
    git clone https://github.com/wokwi/wokwi-boards   -> pass --boards <dir>/boards
    python -m pip install playwright   (and: python -m playwright install chromium)
Run:
    python docs/diagrams/render_wokwi.py --elements ... --boards ...
"""
import argparse
import asyncio
import json
import os
import re
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]
UNITS = {   # --unit: (diagram, output image, title)
    "box": (ROOT / "firmware" / "wokwi" / "diagram.json", ROOT / "docs" / "images" / "wokwi-wiring.png",
            "black box in Wokwi: wiring"),
    "volunteer": (ROOT / "firmware" / "wokwi-volunteer" / "diagram.json",
                  ROOT / "docs" / "images" / "wokwi-volunteer-wiring.png", "volunteer unit in Wokwi: wiring"),
}
DIAGRAM, OUT, TITLE = UNITS["box"]
MM = 3.7795  # px per mm, as in the Wokwi part artwork

NAMES = {"esp": "ESP32 DevKit", "imu1": "MPU6050 (motion)", "oled1": "SSD1306 OLED", "gps1": "GPS (NEO-6M stand-in)",
         "bz1": "Buzzer", "led1": "", "led2": "", "led3": "", "btn1": "", "btn2": "", "btn3": "", "r1": "", "r2": "", "r3": ""}
ROW_NAMES = {"led1": "Red LED (alert)", "led2": "Amber LED (helper coming)", "led3": "Green LED (confirmed)",
             "btn1": "CANCEL button", "btn2": "SOS button", "btn3": "RESET button"}
ROW_NAMES_VOL = {"led1": "Red LED (crash nearby)", "led2": "Blue LED (gateway: has network)", "btn1": "ACCEPT button", "btn2": "RESET button"}
PIN_LABEL = {"esp": lambda p: ("GPIO" + p) if p.isdigit() else p}


def board_json(path: Path) -> dict:
    txt = re.sub(r"/\*.*?\*/", "", path.read_text(), flags=re.S)
    return json.loads(txt)


def build_html(diagram: dict, bundle: str, boards: Path) -> str:
    parts_html, pin_js = [], {}
    for p in diagram["parts"]:
        x, y, t = p["left"], p["top"], p["type"]
        if t.startswith("board-"):
            b = boards / t[len("board-"):]
            meta = board_json(b / "board.json")
            svg = (b / "board.svg").read_text()
            svg = re.sub(r"<\?xml.*?\?>", "", svg)
            w, h = meta["width"] * MM, meta["height"] * MM
            svg = re.sub(r"<svg", f'<svg style="width:{w}px;height:{h}px"', svg, count=1)
            parts_html.append(f'<div class="part" id="{p["id"]}" style="left:{x}px;top:{y}px">{svg}</div>')
            pin_js[p["id"]] = {k: [v["x"] * MM, v["y"] * MM] for k, v in meta["pins"].items()}
        elif t.startswith("chip-"):
            parts_html.append(f'<div class="part chip" id="{p["id"]}" style="left:{x}px;top:{y}px">'
                              f'<div class="cb">GPS sim<small>NMEA 9600</small></div></div>')
            # custom chips: pins down the left, then up the right (like a DIP package)
            pin_js[p["id"]] = {"VCC": [0, 18], "GND": [0, 46], "RX": [96, 18], "TX": [96, 46]}
        else:
            tag = t
            attrs = " ".join(f'{k}="{v}"' for k, v in p.get("attrs", {}).items() if k not in ("key", "volume"))
            parts_html.append(f'<div class="part" id="{p["id"]}" style="left:{x}px;top:{y}px"><{tag} {attrs}></{tag}></div>')
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><script src="{bundle}"></script><style>
body{{margin:0;background:#fff;font-family:Inter,"Segoe UI",Arial,sans-serif}}
#fig{{position:relative;width:1250px;height:860px;background:#f7f8fa;border-radius:18px;overflow:hidden}}
#stage{{position:absolute;left:400px;top:360px}}
.part{{position:absolute}} .part svg{{display:block}}
.chip{{width:96px;height:64px}} .chip .cb{{position:absolute;inset:0 8px;background:#222;border-radius:4px;color:#fff;
 font-weight:700;font-size:13px;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;line-height:1.1}}
.chip small{{font-weight:400;font-size:9px;color:#bbb}}
.lbl{{position:absolute;font-size:12px;font-weight:700;color:#24292f;white-space:nowrap;transform:translateX(-50%)}}
svg#wires{{position:absolute;left:0;top:0;overflow:visible;pointer-events:none}}
h2{{position:absolute;left:30px;top:16px;margin:0;font-size:24px;color:#0f1420}} h2 b{{color:#d6343a}}
.sub{{position:absolute;left:30px;top:50px;font-size:14px;color:#57606a}}
table{{position:absolute;right:26px;top:90px;border-collapse:collapse;font-size:12.5px;background:#fff;border-radius:10px;
 box-shadow:0 1px 4px #0002}} td,th{{padding:4px 10px;border-bottom:1px solid #eaecef;text-align:left}} th{{background:#0f1420;color:#fff}}
.sw{{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:middle}}
</style></head><body><div id="fig">
<h2><b>resQbox</b> {TITLE}</h2>
<div class="sub">Same pins as the real ESP32 board. Drawn from {DIAGRAM.relative_to(ROOT).as_posix()}</div>
<div id="stage">{''.join(parts_html)}<svg id="wires" width="10" height="10"></svg></div>
<table id="tbl"><tr><th>Part pin</th><th>ESP32 pin</th></tr></table>
</div><script>
const D = {json.dumps(diagram)};
const PINS = {json.dumps(pin_js)};
const NAMES = {json.dumps(NAMES)};
const ROWN = {json.dumps(ROW_NAMES)};
const COLORS = {{red:"#e5534b",black:"#24292f",green:"#2da44e",blue:"#2f81f7",orange:"#f0883e",purple:"#8957e5",gold:"#d4a72c"}};
function pinPos(ref) {{
  const [id, pin] = ref.split(":");
  const el = document.getElementById(id);
  const part = D.parts.find(p => p.id === id);
  let xy = PINS[id] && PINS[id][pin];
  if (!xy) {{ const c = el.firstElementChild; const pi = (c.pinInfo || []).find(q => q.name === pin); xy = pi ? [pi.x, pi.y] : [0, 0]; }}
  return [part.left + xy[0], part.top + xy[1]];
}}
setTimeout(() => {{
  const svg = document.getElementById("wires");
  let s = "";
  const rows = [];
  D.connections.forEach(([a, b, color]) => {{
    if (a.startsWith("$") || b.startsWith("$")) return;
    const [x1, y1] = pinPos(a), [x2, y2] = pinPos(b);
    const c = COLORS[color] || color || "#888";
    const mx = (x1 + x2) / 2;
    s += `<polyline points="${{x1}},${{y1}} ${{x1}},${{(y1+y2)/2}} ${{x2}},${{(y1+y2)/2}} ${{x2}},${{y2}}" fill="none" stroke="${{c}}" stroke-width="2.5" stroke-linejoin="round" opacity=".9"/>`;
    s += `<circle cx="${{x1}}" cy="${{y1}}" r="3" fill="${{c}}"/><circle cx="${{x2}}" cy="${{y2}}" r="3" fill="${{c}}"/>`;
    const [ea, pa] = a.split(":"), [eb, pb] = b.split(":");
    const esp = ea === "esp" ? [a, b] : eb === "esp" ? [b, a] : null;
    if (esp) {{
      const [, ep] = esp[0].split(":"), [oid, op] = esp[1].split(":");
      const oname = ROWN[oid] || NAMES[oid];
      if (ROWN[oid]) rows.push([oname, /^\\d+$/.test(ep) ? "GPIO" + ep : ep, c]);
      else if (oname) rows.push([oname + " " + op, /^\\d+$/.test(ep) ? "GPIO" + ep : ep, c]);
      else {{ const via = D.connections.find(q => q[0] === oid + ":1" || q[1] === oid + ":1");
              const led = via && (via[0].startsWith(oid) ? via[1] : via[0]).split(":")[0];
              rows.push([(ROWN[led] || led) + " via 220 Ω", "GPIO" + ep, c]); }}
    }}
  }});
  svg.innerHTML = s;
  D.parts.forEach(p => {{
    if (!NAMES[p.id]) return;
    const el = document.getElementById(p.id), r = el.getBoundingClientRect(), st = document.getElementById("stage").getBoundingClientRect();
    const d = document.createElement("div"); d.className = "lbl"; d.textContent = NAMES[p.id];
    d.style.left = (r.left - st.left + r.width / 2) + "px"; d.style.top = (r.bottom - st.top + 4) + "px";
    document.getElementById("stage").appendChild(d);
  }});
  const order = r => r[1].startsWith("GPIO") ? +r[1].slice(4) : 1000 + r[1].charCodeAt(0);
  const seen = new Set();
  rows.sort((a, b) => order(a) - order(b)).forEach(r => {{
    const k = r[0] + r[1]; if (seen.has(k)) return; seen.add(k);
    document.getElementById("tbl").insertAdjacentHTML("beforeend", `<tr><td><span class="sw" style="background:${{r[2]}}"></span>${{r[0]}}</td><td>${{r[1]}}</td></tr>`);
  }});
  document.body.dataset.ready = "1";
}}, 600);
</script></body></html>"""


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--elements", required=True)
    ap.add_argument("--boards", required=True, type=Path)
    ap.add_argument("--unit", choices=sorted(UNITS), default="box")
    a = ap.parse_args()
    global DIAGRAM, OUT, TITLE, ROW_NAMES
    DIAGRAM, OUT, TITLE = UNITS[a.unit]
    if a.unit == "volunteer":
        ROW_NAMES = ROW_NAMES_VOL
    html = build_html(json.loads(DIAGRAM.read_text()), Path(a.elements).resolve().as_uri(), a.boards)
    tmp = Path(__file__).with_name("_wokwi_wiring.html")
    tmp.write_text(html)
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None)
            page = await browser.new_page(viewport={"width": 1300, "height": 900}, device_scale_factor=2)
            await page.goto(tmp.as_uri())
            await page.wait_for_selector("body[data-ready]")
            await page.locator("#fig").screenshot(path=str(OUT))
            await browser.close()
    finally:
        tmp.unlink()
    print("wrote", OUT)


asyncio.run(main())
