"""Capture a concept mock-up of a "Live seat availability" page inside the Sourasky Central Library (TAU) site.

Loads the real public pages (cenlib.tau.ac.il) in headless Chrome, injects one new item in the main menu plus a
seat-availability page that follows the site's own look (white page, blue title rule, cyan table headers), and
saves screenshots + meta for business.commercial (--site-assets). Same output layout as ariela_capture.py.

  python -m business.captures.cenlib_capture --seats configs/seats/classroom.json --out business/assets/cenlib \
      --cache runtime/mazeh9_dash_noblur_he.pkl --states 23,21

Output is a CONCEPT mock-up, not the real site.
"""
import argparse
import json
import os
import pickle

from playwright.sync_api import sync_playwright

HOME = "https://cenlib.tau.ac.il/"
INNER = "https://cenlib.tau.ac.il/opening-hours-sourasky"
SHOW_URL, LIVE_URL = "cenlib.tau.ac.il", "cenlib.tau.ac.il/live-seats"
BLUE, CYAN, GREY, INK = "#1b6aa5", "#0aa6e0", "#d9dee0", "#4a4a4a"
ACCENT_BGR = [165, 106, 27]  # BLUE as BGR, used by commercial.py for the highlight rings

STR = {
    "he": dict(
        dir="rtl", align="right", menu="זמינות מושבים", title="זמינות מושבים בזמן אמת",
        intro="כמה מושבים פנויים עכשיו באזורי הלימוד בספרייה. המידע מתעדכן אוטומטית.",
        avail="פנויים עכשיו", of="מתוך {n} מושבים", free="פנוי", busy="תפוס", map="מפת מושבים",
        free_now="מושבים פנויים כרגע", more="עוד {n}", live="חי", upd="עודכן עכשיו",
        note_t="שימו לב:", note="המידע מתעדכן אוטומטית. לא נשמרות תמונות, רק מצב המושבים."),
    "en": dict(
        dir="ltr", align="left", menu="Seat availability", title="Live seat availability",
        intro="How many seats are free right now in the library's study areas. Updated automatically.",
        avail="Free right now", of="of {n} seats", free="Free", busy="Occupied", map="Seat map",
        free_now="Free seats right now", more="+{n} more", live="Live", upd="Updated just now",
        note_t="Note:", note="Updates automatically. No images are stored, only seat status."),
}

HIDE = "#block-sitetau-sitetau-whatsapp-chat,#sliding-popup,.sliding-popup-bottom{display:none!important}"
CSS = f"""<style>
{HIDE}
#lv{{font-family:"Open Sans Hebrew",Arial,sans-serif;color:{INK};padding-top:8px}}
#lv .lv-intro{{font-size:17px;margin:4px 0 22px}}
#lv .lv-label{{background:{CYAN};color:#fff;font-weight:700;font-size:16px;text-align:center;padding:6px 10px}}
#lv .lv-box{{border:1px solid {GREY};border-top:0;padding:18px 22px;margin-bottom:22px}}
#lv .lv-bigrow{{display:flex;align-items:flex-end;gap:18px}}
#lv #lv-big{{font-size:120px;line-height:1;font-weight:700;color:{BLUE}}}
#lv .lv-of{{font-size:24px;padding-bottom:14px}}
#lv .lv-bar{{height:10px;background:{GREY};margin-top:10px}}
#lv .lv-bar i{{display:block;height:100%;background:{BLUE}}}
#lv .lv-legend{{display:flex;gap:26px;margin-top:10px;font-size:15px}}
#lv .lv-legend b{{display:inline-block;width:13px;height:13px;margin:0 7px;vertical-align:-1px}}
#lv .lv-live{{display:flex;align-items:center;gap:10px;font-size:16px;font-weight:700;margin-top:12px}}
#lv .lv-live i{{width:12px;height:12px;border-radius:50%;background:{BLUE};display:inline-block}}
#lv .lv-mapcard svg{{display:block;margin:0 auto}}
#lv .lv-note{{font-size:15px;line-height:1.4}}
</style>"""


def seat_svg(seats, state, width=780, height=300):
    xs = [p[0] for s in seats for p in s["polygon"]]
    ys = [p[1] for s in seats for p in s["polygon"]]
    mnx, mny, mxx, mxy = min(xs), min(ys), max(xs), max(ys)
    sc = min(width / (mxx - mnx), height / (mxy - mny))
    ox, oy = (width - (mxx - mnx) * sc) / 2, (height - (mxy - mny) * sc) / 2
    polys = []
    for s, occ in zip(seats, state):
        pts = " ".join(f"{(x - mnx) * sc + ox:.1f},{(y - mny) * sc + oy:.1f}" for x, y in s["polygon"])
        polys.append(f'<polygon points="{pts}" fill="{GREY if occ else BLUE}" stroke="#fff" stroke-width="2"/>')
    return f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}">{"".join(polys)}</svg>'


def page_html(L, seats, state):
    n = len(seats)
    free = state.count(False)
    return f"""{CSS}
<div id="lv" dir="{L['dir']}" style="text-align:{L['align']}">
  <p class="lv-intro">{L["intro"]}</p>
  <div class="lv-label">{L["avail"]}</div>
  <div class="lv-box">
    <div class="lv-bigrow"><span id="lv-big">{free}</span><span class="lv-of">{L["of"].format(n=n)}</span></div>
    <div class="lv-bar"><i style="width:{free / n * 100:.1f}%"></i></div>
    <div class="lv-legend"><span><b style="background:{BLUE}"></b>{L["free"]}</span><span><b style="background:{GREY}"></b>{L["busy"]}</span></div>
    <div class="lv-live"><i></i>{L["live"]} · {L["upd"]}</div>
  </div>
  <div class="lv-label">{L["map"]}</div>
  <div class="lv-box lv-mapcard">{seat_svg(seats, state)}</div>
  <p class="lv-note"><strong>{L["note_t"]}</strong> {L["note"]}</p>
</div>"""


NAV_JS = """(label) => {
  const a = [...document.querySelectorAll('li.depth-1 > a')].find(x => x.textContent.trim() === 'צרו קשר');
  const li = a.parentElement.cloneNode(true); li.id = 'live-overview-item';
  const na = li.querySelector('a'); na.href = '#'; na.textContent = label; na.removeAttribute('title');
  na.setAttribute('aria-label', label);
  a.parentElement.parentElement.insertBefore(li, a.parentElement);
  // keep the whole menu on one line with the extra item
  const st = document.createElement('style');
  st.textContent = 'li.depth-1 > a{margin:0 5px!important}ul.menu.depth-1{white-space:nowrap}';
  document.head.appendChild(st);
}"""


def rect(pg, sel):
    return pg.evaluate("""(s)=>{const e=document.querySelector(s); if(!e) return null; const b=e.getBoundingClientRect();
        return {x:b.x,y:b.y,w:b.width,h:b.height}}""", sel)


def capture(lang, seats, states, out):
    L = STR[lang]
    meta = {"lang": lang, "files": {}, "url": SHOW_URL, "url_live": LIVE_URL, "accent_bgr": ACCENT_BGR}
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

        # --- the live page inside an inner page of the site (own header, menu, sidebar, title)
        load(INNER)
        pg.evaluate(NAV_JS, L["menu"])
        pg.evaluate("""(L) => {
          document.querySelector('h1.tau-title-element').textContent = L.title;
          document.title = L.title;
          document.querySelectorAll('a.active').forEach(a => { a.textContent = L.menu; a.href = '#'; });
          const upd = document.querySelector('.region-content');
        }""", L)
        for k, st in enumerate(states):
            pg.evaluate("""(h) => {
              document.querySelector('#block-system-main').innerHTML = h;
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
    ap.add_argument("--out", default="business/assets/cenlib")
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
