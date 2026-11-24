"""Capture a concept mock-up of a "Live seat availability" page inside the Colman (College of Management Academic Studies) library site.

Loads the real public page (colman.ac.il/library/library-info) in headless Chrome, injects one new item in the side
menu plus a seat-availability view that follows the site's own look (AlmoniDlAAA font, blue accents, new item in the blue top menu bar), and saves screenshots + meta for business.commercial (--site-assets).

  python -m business.captures.colman_capture --seats configs/seats/classroom.json --out business/assets/colman \
      --cache runtime/mazeh9_dash_noblur_he.pkl --states 23,21

Output is a CONCEPT mock-up, not the real site.
"""
import argparse
import json
import os
import pickle

from playwright.sync_api import sync_playwright

HOME = "https://www.colman.ac.il/library/library-info/"
SHOW_URL, LIVE_URL = "colman.ac.il/library/library-info", "colman.ac.il/library/live-seats"
GREEN, GREY, INK = "#1423bf", "#e3e3e3", "#060909"
ACCENT_BGR = [213, 201, 35]  # GREEN as BGR, used by commercial.py for the highlight rings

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

HIDE = ".toggle_wcag_mobile,.access{display:none!important}"
CSS = f"""<style>
#lv{{color:{INK};padding-top:10px;font-family:AlmoniDlAAA,Arial,sans-serif}}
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
  const first = document.querySelector('.toc-list li');
  const li = first.cloneNode(true); li.id = 'live-overview-item';
  const a = li.querySelector('a'); a.href = '#'; a.textContent = label;
  first.parentElement.insertBefore(li, first);
}"""

HIDE_FIXED = """() => {
  document.querySelectorAll('body *').forEach(e => {
    const s = getComputedStyle(e), r = e.getBoundingClientRect();
    if (s.position === 'fixed' && r.width > 0 && r.width < 400 && r.y > 600 && r.x < 400) e.style.display = 'none';
    if (r.width > 300 && r.width < 1100 && r.y < 120 && e.children.length < 6 && e.textContent.includes('Cookies')) e.style.display = 'none';
  });
  document.querySelectorAll('iframe,[id*=bot],[class*=bot],[class*=chat]').forEach(e => { const r = e.getBoundingClientRect(); if (r.x < 300 && r.y > 600) e.style.display = 'none'; });
}"""

NAV_JS = """(label) => {
  const a0 = [...document.querySelectorAll('ul.nav-main a')].find(x => x.textContent.trim() === 'הספרייה');
  const first = a0.closest('li');
  const li = first.cloneNode(true); li.id = 'live-overview-item';
  li.classList.remove('li-parent');
  const a = li.querySelector('a'); a.href = '#'; a.removeAttribute('aria-haspopup'); a.removeAttribute('data-open'); a.textContent = label;
  first.after(li);
}"""

SHRINK_HERO = """() => {
  const h1 = document.querySelector('.pagein_head h1'), box = h1 && h1.closest('.box');
  if (box && !box.dataset.moved) {
    const hero = document.querySelector('.pagein_head').getBoundingClientRect();
    const dy = (hero.top + 125) - h1.getBoundingClientRect().top;
    box.style.transform = `translateY(${dy}px)`; box.dataset.moved = 1;
  }
  document.querySelectorAll('.pagein_head, .pagein_head .swiper-container, .pagein_head .swiper-wrapper, .pagein_head .swiper-slide').forEach(e => { e.style.cssText += ';height:250px!important;min-height:0!important;overflow:hidden'; });
}"""


def rect(pg, sel):
    return pg.evaluate("""(s)=>{const e=document.querySelector(s); if(!e) return null; const b=e.getBoundingClientRect();
        return {x:b.x,y:b.y,w:b.width,h:b.height}}""", sel)


def capture(lang, seats, states, out):
    L = STR[lang]
    meta = {"lang": lang, "files": {}, "url": SHOW_URL, "url_live": LIVE_URL, "accent_bgr": ACCENT_BGR,
            "nav_zoom": 0.80, "caption_band": 0.92}
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        pg = b.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=2)

        def shot(name):
            path = os.path.join(out, name)
            pg.evaluate(HIDE_FIXED)
            pg.mouse.move(8, 540)
            pg.wait_for_timeout(350)
            pg.screenshot(path=path)
            return name

        def load(url):
            pg.goto(url, wait_until="networkidle", timeout=60000)
            pg.wait_for_timeout(4500)
            pg.add_style_tag(content=HIDE)
            pg.evaluate(SHRINK_HERO)
            pg.wait_for_timeout(800)

        # --- home: before / after (new menu item) / hover
        load(HOME)
        if lang == "he":
            meta["files"]["home_before"] = shot("home_before.png")
        pg.evaluate(NAV_JS, L["menu"])
        pg.wait_for_timeout(1500)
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
          document.querySelector('#live-overview-item a').style.cssText += ';font-weight:700;color:#fff;border-bottom:3px solid #fff';
          document.querySelector('h1').textContent = L.title;
          const crumb = [...document.querySelectorAll('strong')].find(x => x.textContent.includes('יצירת קשר'));
          if (crumb) crumb.textContent = L.title;
          document.title = L.title;
        }""", L)
        for k, st in enumerate(states):
            pg.evaluate("""(h) => {
              const base = document.querySelector('#baseLevel');
              let after = false; [...base.children].forEach(k => { if (after) k.remove(); if (k.id === 'pagein_head') after = true; });
              base.insertAdjacentHTML('beforeend', '<section id="lv-wrap" style="padding:36px 240px 50px;background:#fff">' + h + '</section>');
              document.documentElement.scrollTop = 0;
            }""", page_html(L, seats, st))
            pg.wait_for_timeout(500)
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
    ap.add_argument("--out", default="business/assets/colman")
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
