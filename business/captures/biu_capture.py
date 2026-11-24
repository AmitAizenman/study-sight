"""Capture a concept mock-up of a "Live seat availability" view for the Bar-Ilan University Libraries site (lib.biu.ac.il).

The real site blocks automated browsers (bot check), so this builds the mock-up from a screenshot you saved yourself:
business/assets/biu/home.png (the library home page, full width). It re-renders that screenshot in Chrome, adds a new
menu item in the green menu bar and a seat-availability view under the real header, and saves screenshots + meta for
business.commercial (--site-assets).

  python -m business.captures.biu_capture --seats configs/seats/cam3.json --out business/assets/biu \
      --cache runtime/cam3_gate_dash_noblur_he.pkl --states 49,46 --langs he

Output is a CONCEPT mock-up, not the real site.
"""
import argparse
import base64
import json
import os
import pickle

import cv2
from playwright.sync_api import sync_playwright

SHOW_URL, LIVE_URL = "lib.biu.ac.il", "lib.biu.ac.il/live-seats"
GREEN, GREY, INK = "#2c673c", "#d9dee0", "#0c2712"
ACCENT_BGR = [227, 203, 140]  # light blue (#8ccbe3) as BGR: the ring must stand out on the green menu bar
HEADER_ORIG_H, HOME_ORIG_H = 364, 1388  # rows of home.png: header + menu bar / header + hero (below that: window edge)
FONT = '<link href="https://fonts.googleapis.com/css2?family=Heebo:wght@400;500;700;800&display=swap" rel="stylesheet">'

STR = {
    "he": dict(
        dir="rtl", align="right", menu="זמינות מושבים", title="זמינות מושבים בזמן אמת", h2="זמינות מושבים בזמן אמת",
        intro="כמה מושבים פנויים עכשיו באזורי הלימוד בספרייה. המידע מתעדכן אוטומטית.",
        avail="פנויים עכשיו", of="מתוך {n} מושבים", free="פנוי", busy="תפוס", map="מפת מושבים",
        live="חי", upd="עודכן עכשיו",
        note_t="שימו לב:", note="המידע מתעדכן אוטומטית. לא נשמרות תמונות, רק מצב המושבים."),
    "en": dict(
        dir="ltr", align="left", menu="Seat availability", title="Live seat availability", h2="Live seat availability",
        intro="How many seats are free right now in the library's study areas. Updated automatically.",
        avail="Free right now", of="of {n} seats", free="Free", busy="Occupied", map="Seat map",
        live="Live", upd="Updated just now",
        note_t="Note:", note="Updates automatically. No images are stored, only seat status."),
}

CSS = f"""<style>
#lv{{color:{INK};padding-top:10px;font-family:Heebo,"Arial Hebrew",Arial,sans-serif}}
#lv h2{{font-size:34px;font-weight:700;margin:0 0 4px}}
#lv .lv-intro{{font-size:18px;margin:0 0 16px}}
#lv .lv-grid{{display:flex;gap:20px;align-items:stretch}}
#lv .lv-card{{border:1px solid {GREY};border-radius:12px;padding:14px 22px;background:#fff}}
#lv .lv-count{{width:370px}}
#lv .lv-map{{flex:1}}
#lv .lv-label{{font-size:20px;font-weight:700;color:{GREEN};margin-bottom:4px}}
#lv .lv-bigrow{{display:flex;align-items:flex-end;gap:12px}}
#lv #lv-big{{font-size:96px;line-height:1;font-weight:700;color:{GREEN}}}
#lv .lv-of{{font-size:20px;padding-bottom:12px}}
#lv .lv-bar{{height:10px;border-radius:6px;background:{GREY};margin-top:8px;overflow:hidden}}
#lv .lv-bar i{{display:block;height:100%;background:{GREEN}}}
#lv .lv-legend{{display:flex;gap:22px;margin-top:8px;font-size:15px}}
#lv .lv-legend b{{display:inline-block;width:13px;height:13px;border-radius:3px;margin:0 7px;vertical-align:-1px}}
#lv .lv-live{{display:flex;align-items:center;gap:10px;font-size:16px;font-weight:700;margin-top:12px}}
#lv .lv-live i{{width:12px;height:12px;border-radius:50%;background:{GREEN};display:inline-block}}
#lv .lv-map svg{{display:block;margin:0 auto}}
#lv .lv-note{{font-size:14px;margin:10px 0 0}}
</style>"""


def seat_svg(seats, state, width=470, height=270):
    xs = [p[0] for s in seats for p in s["polygon"]]
    ys = [p[1] for s in seats for p in s["polygon"]]
    mnx, mny, mxx, mxy = min(xs), min(ys), max(xs), max(ys)
    sc = min(width / (mxx - mnx), height / (mxy - mny))
    ox, oy = (width - (mxx - mnx) * sc) / 2, (height - (mxy - mny) * sc) / 2
    polys = []
    for s, occ in zip(seats, state):
        pts = " ".join(f"{(x - mnx) * sc + ox:.1f},{(y - mny) * sc + oy:.1f}" for x, y in s["polygon"])
        polys.append(f'<polygon points="{pts}" fill="{GREY if occ else GREEN}" stroke="#fff" stroke-width="2"/>')
    return f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}">{"".join(polys)}</svg>'


def page_html(L, seats, state):
    n = len(seats)
    free = state.count(False)
    return f"""{CSS}
<div id="lv" dir="{L['dir']}" style="text-align:{L['align']}">
  <h2>{L["h2"]}</h2>
  <p class="lv-intro">{L["intro"]}</p>
  <div class="lv-grid">
    <div class="lv-card lv-count">
      <div class="lv-label">{L["avail"]}</div>
      <div class="lv-bigrow"><span id="lv-big">{free}</span><span class="lv-of">{L["of"].format(n=n)}</span></div>
      <div class="lv-bar"><i style="width:{free / n * 100:.1f}%"></i></div>
      <div class="lv-legend"><span><b style="background:{GREEN}"></b>{L["free"]}</span><span><b style="background:{GREY}"></b>{L["busy"]}</span></div>
      <div class="lv-live"><i></i>{L["live"]} · {L["upd"]}</div>
      <p class="lv-note"><strong>{L["note_t"]}</strong> {L["note"]}</p>
    </div>
    <div class="lv-card lv-map"><div class="lv-label">{L["map"]}</div>{seat_svg(seats, state)}</div>
  </div>
</div>"""



BASE = """<style>html,body{margin:0;padding:0;background:#f3f4f8}
#pg{position:relative;width:1920px;height:1080px;overflow:hidden;background:#f3f4f8;font-family:Heebo,"Arial Hebrew",Arial,sans-serif}
#pg img{display:block;width:1920px}
#live-overview-item{position:absolute;top:184px;height:40px;right:1167px;width:142px;display:flex;align-items:center;justify-content:center;
  color:#f6faf1;font-size:19px;font-weight:500;white-space:nowrap}
#live-overview-item.hover{color:#8ccbe3;border-bottom:3px solid #8ccbe3}
#live-overview-item.active{color:#fff;font-weight:700;border-bottom:3px solid #8ccbe3}
#nav-cover{position:absolute;top:178px;left:560px;width:230px;height:54px;background:#2c673c}
#lv-wrap{position:absolute;top:232px;left:0;width:1920px;height:848px;background:#f6faf1}
#lv-title{padding:30px 240px 0;font-size:54px;font-weight:800;color:#0c2712;text-align:right}
#lv-body{padding:14px 240px 0}
#lv h2{display:none}
#lv-foot{position:absolute;left:0;bottom:0;width:1920px;height:70px;background:#18402a}
</style>"""


def b64(path, rows=None):
    im = cv2.imread(path)
    if rows:
        im = im[:rows]
    ok, buf = cv2.imencode(".png", im)
    return "data:image/png;base64," + base64.b64encode(buf).decode()


def page(img, item=None, live=None):
    it = f'<div id="live-overview-item" class="{item[1]}">{item[0]}</div>' if item else ""
    cover = ""
    lv = ""
    if live:
        title, body = live
        lv = f'<div id="lv-wrap"><div id="lv-title" dir="rtl">{title}</div><div id="lv-body">{body}</div><div id="lv-foot"></div></div>'
    return f"<!doctype html><html><head><meta charset=utf-8>{FONT}{BASE}{CSS}</head><body><div id=pg><img src=\"{img}\">{cover}{it}{lv}</div></body></html>"


def rect(pg, sel):
    return pg.evaluate("""(s)=>{const e=document.querySelector(s); if(!e) return null; const b=e.getBoundingClientRect();
        return {x:b.x,y:b.y,w:b.width,h:b.height}}""", sel)


def capture(lang, seats, states, out, src):
    L = STR[lang]
    full, head = b64(src, HOME_ORIG_H), b64(src, HEADER_ORIG_H)
    meta = {"lang": lang, "files": {}, "url": SHOW_URL, "url_live": LIVE_URL, "accent_bgr": ACCENT_BGR,
            "nav_zoom": 0.80, "caption_band": 0.92}
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        pg = b.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=2)

        def show(html):
            pg.set_content(html, wait_until="networkidle")
            pg.evaluate("document.fonts.ready")
            pg.wait_for_timeout(600)

        def shot(name):
            path = os.path.join(out, name)
            pg.screenshot(path=path)
            return name

        show(page(full))
        if lang == "he":
            meta["files"]["home_before"] = shot("home_before.png")
        show(page(full, (L["menu"], "")))
        meta["files"]["home_after"] = shot(f"home_after_{lang}.png")
        meta["nav_item"] = rect(pg, "#live-overview-item")
        show(page(full, (L["menu"], "hover")))
        meta["files"]["home_hover"] = shot(f"home_hover_{lang}.png")
        for k, st in enumerate(states):
            show(page(head, (L["menu"], "active"), (L["title"], page_html(L, seats, st))))
            if k == 0:
                meta["big"] = rect(pg, "#lv-big")
                meta["map"] = rect(pg, ".lv-map svg")
            meta["files"][f"live_{k}"] = shot(f"live_{lang}_{k}.png")
        b.close()
    with open(os.path.join(out, f"meta_{lang}.json"), "w") as f:
        json.dump(meta, f, indent=1)
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seats", required=True)
    ap.add_argument("--out", default="business/assets/biu")
    ap.add_argument("--src", default="business/assets/biu/home.png", help="your own screenshot of lib.biu.ac.il")
    ap.add_argument("--states", default="49,46", help="comma list: number of FREE seats for each page state")
    ap.add_argument("--langs", default="he,en")
    ap.add_argument("--cache", help="the --cache file written by commercial.py: page states are taken from the video's own run")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    seats = json.load(open(args.seats))["seats"]
    wanted = [int(x) for x in args.states.split(",")]
    if args.cache:
        _, st, _ = pickle.load(open(args.cache, "rb"))
        states = []
        for w in wanted:
            hit = next((s for s in st if s.count(False) == w), None)
            if hit is None:
                raise SystemExit(f"the video never shows {w} free seats; pick from {sorted({s.count(False) for s in st})}")
            states.append(hit)
    else:
        states = [[i >= (len(seats) - w) for i in range(len(seats))] for w in wanted]
    for lang in args.langs.split(","):
        capture(lang, seats, states, args.out, args.src)
        print("captured", lang)


if __name__ == "__main__":
    main()
