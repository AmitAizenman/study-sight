"""Capture a concept mock-up of a "Live seat availability" page inside the Seminar HaKibbutzim (SMKB) library site.

Loads the real public page (smkb.ac.il/library/services/) in headless Chrome, injects one new item in the side
menu plus a seat-availability view that follows the site's own look (Foodi/Assistant fonts, green accents, grey
sidebar), and saves screenshots + meta for business.commercial (--site-assets).

  python -m business.captures.smkb_capture --seats configs/seats/classroom.json --out business/assets/smkb \
      --cache runtime/mazeh9_dash_noblur_he.pkl --states 23,21

Output is a CONCEPT mock-up, not the real site.
"""
import argparse
import json
import os
import pickle

from playwright.sync_api import sync_playwright

HOME = "https://www.smkb.ac.il/library/services/"
SHOW_URL, LIVE_URL = "smkb.ac.il/library/services", "smkb.ac.il/library/live-seats"
GREEN, GREY, INK = "#3dae51", "#d9dee0", "#000000"
ACCENT_BGR = [81, 174, 61]  # GREEN as BGR, used by commercial.py for the highlight rings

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

HIDE = "#twb-consent-banner{display:none!important}"
CSS = f"""<style>
#lv{{color:{INK};padding-top:10px}}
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


NAV_JS = """(label) => {
  const items = [...document.querySelectorAll('.sideMenuContainer > ul > li')];
  const tpl = items.find(x => x.textContent.includes('מאגרי מידע'));
  const li = tpl.cloneNode(true); li.id = 'live-overview-item';
  li.querySelectorAll('ul').forEach(u => u.remove());
  const a = li.querySelector('a'); a.href = '#';
  [...a.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim()).forEach(n => n.textContent = label);
  tpl.parentElement.insertBefore(li, tpl);
}"""


def rect(pg, sel):
    return pg.evaluate("""(s)=>{const e=document.querySelector(s); if(!e) return null; const b=e.getBoundingClientRect();
        return {x:b.x,y:b.y,w:b.width,h:b.height}}""", sel)


def capture(lang, seats, states, out):
    L = STR[lang]
    meta = {"lang": lang, "files": {}, "url": SHOW_URL, "url_live": LIVE_URL, "accent_bgr": ACCENT_BGR,
            "nav_zoom": 0.75, "caption_band": 0.7}
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        pg = b.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=2)

        def shot(name):
            path = os.path.join(out, name)
            pg.mouse.move(1000, 1070)
            pg.wait_for_timeout(350)
            pg.screenshot(path=path)
            return name

        def load(url):
            pg.goto(url, wait_until="networkidle", timeout=60000)
            pg.wait_for_timeout(1500)
            pg.add_style_tag(content=HIDE)

        # --- home: before / after (new menu item) / hover
        load(HOME)
        if lang == "he":
            meta["files"]["home_before"] = shot("home_before.png")
        pg.evaluate(NAV_JS, L["menu"])
        pg.wait_for_timeout(300)
        meta["files"]["home_after"] = shot(f"home_after_{lang}.png")
        meta["nav_item"] = rect(pg, "#live-overview-item a")
        pg.hover("#live-overview-item a")
        pg.wait_for_timeout(500)
        pg.screenshot(path=os.path.join(out, f"home_hover_{lang}.png"))
        meta["files"]["home_hover"] = f"home_hover_{lang}.png"

        # --- the live view: new item active, hero title and breadcrumb renamed
        load(HOME)
        pg.evaluate(NAV_JS, L["menu"])
        pg.evaluate("""(L) => {
          // old active entry -> plain item; new entry -> active (green circle), as the site marks the current page
          const first = document.querySelector('.sideMenuContainer > ul > li a');
          first.style.cssText += ';color:#000;font-weight:400';
          const fs = first.querySelector('svg');
          if (fs) { fs.style.background = 'transparent'; fs.style.fill = '#3dae51'; fs.querySelectorAll('path').forEach(x => x.style.fill = '#3dae51'); }
          const a = document.querySelector('#live-overview-item a');
          a.style.cssText += ';font-weight:700;color:#3dae51';
          const ns = a.querySelector('svg');
          if (ns) { ns.style.background = '#3dae51'; ns.style.fill = '#fff'; ns.style.borderRadius = '50%'; }
          document.querySelector('h1').textContent = L.menu;
          const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          for (let n = w.nextNode(); n; n = w.nextNode()) {
            if (n.textContent.trim() === 'הספרייה לשירותך' && n.parentElement.getBoundingClientRect().y < 200) n.textContent = L.menu;
          }
          document.title = L.title;
        }""", L)
        for k, st in enumerate(states):
            pg.evaluate("""(h) => {
              document.querySelector('div.z-10.col-span-9').innerHTML = h;
              document.documentElement.scrollTop = 0;
            }""", page_html(L, seats, st))
            pg.wait_for_timeout(500)
            if k == 0:
                meta["big"] = rect(pg, "#lv-big")
                meta["map"] = rect(pg, ".lv-mapcard svg")
            meta["files"][f"live_{k}"] = shot(f"live_{lang}_{k}.png")
        b.close()
    with open(os.path.join(out, f"meta_{lang}.json"), "w") as f:
        json.dump(meta, f, indent=1)
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seats", required=True)
    ap.add_argument("--out", default="business/assets/smkb")
    ap.add_argument("--states", default="23,21", help="comma list: number of FREE seats for each page state")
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
        capture(lang, seats, states, args.out)
        print("captured", lang)


if __name__ == "__main__":
    main()
