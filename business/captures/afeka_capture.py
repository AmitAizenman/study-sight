"""Capture a concept mock-up of a "Live seat availability" tab inside the Afeka College library page.

Loads the real public page in headless Chrome, injects one new tab in the page's sub-navigation plus a
seat-availability view that follows the site's own look (RAG Sans, teal accents, white sections), and saves
screenshots + meta for business.commercial (--site-assets). Same output layout as ariela_capture.py.

  python -m business.captures.afeka_capture --seats configs/seats/classroom.json --out business/assets/afeka \
      --cache runtime/mazeh9_dash_noblur_he.pkl --states 23,21

Output is a CONCEPT mock-up, not the real site.
"""
import argparse
import json
import os
import pickle

from playwright.sync_api import sync_playwright

HOME = "https://www.afeka.ac.il/student-experience/student-services/library/"
SHOW_URL, LIVE_URL = "afeka.ac.il/library", "afeka.ac.il/library/live-seats"
GREEN, GREY, INK = "#14967d", "#d9dee0", "#00000b"
ACCENT_BGR = [125, 150, 20]  # GREEN as BGR, used by commercial.py for the highlight rings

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

HIDE = ("html,body,#wrapper,#main{background:#fff!important}.sticky-form-closed,.__ic_content,[class*='__ic_']{display:none!important}"
        ".hero-section .holder,.hero-section .slides,.hero-section .slick-list{height:330px!important;min-height:0!important}")
CSS = f"""<style>
#lv{{color:{INK};font-family:"RAG Sans",Arial,sans-serif;max-width:1680px;margin:0 auto;padding:0 0 70px;margin-top:-115px}}
#lv h2{{font-size:40px;font-weight:700;margin:0 0 4px}}
#lv .lv-intro{{font-size:19px;margin:0 0 16px}}
#lv .lv-grid{{display:flex;gap:28px;align-items:stretch}}
#lv .lv-card{{border:1px solid {GREY};border-radius:4px;padding:14px 28px;background:#fff}}
#lv .lv-count{{width:520px}}
#lv .lv-map{{flex:1}}
#lv .lv-label{{font-size:22px;font-weight:700;color:{GREEN};margin-bottom:6px}}
#lv .lv-bigrow{{display:flex;align-items:flex-end;gap:14px}}
#lv #lv-big{{font-size:104px;line-height:1;font-weight:700;color:{GREEN}}}
#lv .lv-of{{font-size:24px;padding-bottom:14px}}
#lv .lv-bar{{height:10px;background:{GREY};margin-top:10px;overflow:hidden}}
#lv .lv-bar i{{display:block;height:100%;background:{GREEN}}}
#lv .lv-legend{{display:flex;gap:24px;margin-top:10px;font-size:16px}}
#lv .lv-legend b{{display:inline-block;width:13px;height:13px;margin:0 7px;vertical-align:-1px}}
#lv .lv-live{{display:flex;align-items:center;gap:10px;font-size:17px;font-weight:700;margin-top:14px}}
#lv .lv-live i{{width:12px;height:12px;border-radius:50%;background:{GREEN};display:inline-block}}
#lv .lv-map svg{{display:block;margin:0 auto}}
#lv .lv-note{{font-size:15px;margin:12px 0 0}}
</style>"""


def seat_svg(seats, state, width=1000, height=250):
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
  const first = document.querySelector('#page-nav ul > li');
  const li = first.cloneNode(true); li.id = 'live-overview-item';
  const na = li.querySelector('a'); na.href = '#'; na.textContent = label;
  first.after(li);
}"""


def rect(pg, sel):
    return pg.evaluate("""(s)=>{const e=document.querySelector(s); if(!e) return null; const b=e.getBoundingClientRect();
        return {x:b.x,y:b.y,w:b.width,h:b.height}}""", sel)


def capture(lang, seats, states, out):
    L = STR[lang]
    meta = {"lang": lang, "files": {}, "url": SHOW_URL, "url_live": LIVE_URL, "accent_bgr": ACCENT_BGR,
            "nav_zoom": 0.9, "caption_band": 0.92}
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

        # --- the live view: shorter hero, new tab active, content replaced
        load(HOME)
        pg.evaluate(NAV_JS, L["menu"])
        pg.evaluate("""(L) => {
          const a = document.querySelector('#live-overview-item a');
          a.style.cssText = 'font-weight:700;border-bottom:3px solid #14967d;padding-bottom:8px';
          document.querySelector('h1').textContent = L.title;
          document.querySelectorAll('.hero-section a.btn, .hero-section .btn').forEach(e => e.style.display = 'none');
          const bc = [...document.querySelectorAll('.breadcrumb *, [class*=breadcrumb] *')].filter(e => e.children.length === 0
            && e.textContent.trim() === 'ספרייה');
          bc.forEach(e => e.textContent = L.menu);
          document.title = L.title;
        }""", L)
        for k, st in enumerate(states):
            pg.evaluate("""(h) => {
              document.querySelector('.umb-block-list').innerHTML = h;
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
    ap.add_argument("--out", default="business/assets/afeka")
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
