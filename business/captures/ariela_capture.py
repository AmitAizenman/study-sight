"""Capture a concept mock-up of a "Live overview" category inside the Beit Ariela website.

Loads the real public pages in headless Chrome, injects a new menu item and a seat-availability
page built with the site's own markup and styles, and saves screenshots for the commercial.

  python -m business.captures.ariela_capture --seats configs/seats/classroom.json --out business/assets/ariela --states 23,21

Nothing is submitted to the site; the changes exist only in the local browser session.
Output is a CONCEPT mock-up, not the real site.
"""
import argparse
import json
import os
import re

from playwright.sync_api import sync_playwright

HOME = "https://ariela.today/"
ROOMS = "https://ariela.today/booking/ba-rooms"
BLUE, BLACK, GOLD = "#2f2fff", "#0d1d23", "#AF8C55"

STR = {
    "he": dict(
        dir="rtl", align="right", menu="סקירה חיה", title="בית אריאלה - סקירה חיה",
        intro="זמינות המושבים באזורי הלימוד, בזמן אמת.<br>המידע מתעדכן אוטומטית.",
        step1="שלב 01", s1="מצב כללי", step2="שלב 02", s2="מפת מושבים", step3="שלב 03", s3="מושבים פנויים כרגע",
        of="מתוך {n} מושבים", free="פנוי", busy="תפוס", more="עוד {n}", nav_group="אזורי לימוד",
        nav_a="בית אריאלה", nav_b="מגדל שלום", nav_title="סקירה חיה", upd="עודכן", now="עכשיו",
        hours_t="שעות פעילות", hours="ראשון · חמישי 10:00—21:45<br>שישי 9:00—11:45<br>שבת 10:00—15:45",
        occ_t="תפוסה", note_t="שימו לב:", note="המידע מתעדכן אוטומטית. לא נשמרות תמונות, רק מצב המושבים."),
    "en": dict(
        dir="ltr", align="left", menu="Live overview", title="Beit Ariela - Live overview",
        intro="Seat availability in the study areas, in real time.<br>Updated automatically.",
        step1="Step 01", s1="Overview", step2="Step 02", s2="Seat map", step3="Step 03", s3="Free right now",
        of="of {n} seats", free="Free", busy="Occupied", more="+{n} more", nav_group="Study areas",
        nav_a="Beit Ariela", nav_b="Migdal Shalom", nav_title="Live overview", upd="Updated", now="just now",
        hours_t="Opening hours", hours="Sun-Thu 10:00-21:45<br>Fri 9:00-11:45<br>Sat 10:00-15:45",
        occ_t="Occupancy", note_t="Note:", note="Updates automatically. No images are stored, only seat status."),
}

CSS = f"""
<style>
.lv-step{{font-family:NarkissBlock,sans-serif;font-weight:700;font-size:15px;margin:0}}
.lv-rule{{border-top:2px solid #000;margin-top:26px;padding-top:22px}}
.lv-row{{display:flex;align-items:flex-end;gap:22px}}
.lv-big{{font-family:HadassahFriedlaender,serif;font-size:168px;line-height:.95;color:{GOLD};font-weight:700}}
.lv-of{{font-size:30px;padding-bottom:14px}}
.lv-bar{{height:8px;background:#e4e4e4;margin-top:24px}}
.lv-bar i{{display:block;height:100%;background:{BLUE}}}
.lv-legend{{display:flex;gap:26px;margin-top:10px;font-size:17px}}
.lv-legend b{{display:inline-block;width:14px;height:14px;margin:0 8px;vertical-align:-1px}}
.lv-boxes{{display:flex;flex-wrap:wrap;gap:10px;margin-top:16px}}
.lv-boxes span{{min-width:52px;height:46px;padding:0 10px;border:1px solid #000;display:flex;align-items:center;justify-content:center;font-family:NarkissBlock,sans-serif;font-size:17px}}
.lv-boxes span.f{{background:{BLUE};border-color:{BLUE};color:#fff}}
.lv-side p{{margin:0;font-size:17px;line-height:1.35}}
.lv-side .sec{{border-top:1px solid #000;padding:16px 0 18px}}
.lv-side .sec strong{{display:block;font-size:17px}}
.lv-live{{border:1px solid #000;padding:18px 20px;display:flex;align-items:center;gap:14px;font-size:20px}}
.lv-live i{{width:14px;height:14px;border-radius:50%;background:{BLUE};display:inline-block}}
.cc-window,#cookie-consent,.cookieconsent{{display:none!important}}
</style>
"""


def seat_svg(seats, state, width=907, height=430):
    xs = [p[0] for s in seats for p in s["polygon"]]
    ys = [p[1] for s in seats for p in s["polygon"]]
    mnx, mny, mxx, mxy = min(xs), min(ys), max(xs), max(ys)
    sc = min(width / (mxx - mnx), height / (mxy - mny))
    ox, oy = (width - (mxx - mnx) * sc) / 2, (height - (mxy - mny) * sc) / 2
    polys = []
    for s, occ in zip(seats, state):
        pts = " ".join(f"{(x - mnx) * sc + ox:.1f},{(y - mny) * sc + oy:.1f}" for x, y in s["polygon"])
        polys.append(f'<polygon points="{pts}" fill="{BLACK if occ else BLUE}" stroke="#fff" stroke-width="2"/>')
    return f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}">{"".join(polys)}</svg>'


def main_html(L, seats, state):
    n = len(seats)
    free_ids = [s["id"] for s, o in zip(seats, state) if not o]
    free = len(free_ids)
    shown = free_ids[:11] if free > 12 else free_ids
    boxes = "".join(f'<span class="f">{i}</span>' for i in shown)
    if free > 12:
        boxes += f'<span>{L["more"].format(n=free - 11)}</span>'
    pct = free / n * 100
    return f"""{CSS}
<div class="booking-place-header" style="direction:{L['dir']};text-align:{L['align']}"><div class="library-header-content">
  <h1 class="booking-place-title">{L["title"]}</h1>
  <div class="booking-place-main-text"><p>{L["intro"]}</p></div></div></div>
<div class="lv-rule" style="direction:{L['dir']};text-align:{L['align']}">
  <p class="lv-step">{L["step1"]}</p><p class="lv-step" style="font-weight:400">{L["s1"]}</p>
  <div class="lv-row" style="margin-top:6px;justify-content:flex-start"><span id="lv-big" class="lv-big">{free}</span>
    <span class="lv-of">{L["of"].format(n=n)}</span></div>
  <div class="lv-bar"><i style="width:{pct:.0f}%"></i></div>
</div>
<div class="lv-rule" style="direction:{L['dir']};text-align:{L['align']}">
  <p class="lv-step">{L["step2"]}</p><p class="lv-step" style="font-weight:400">{L["s2"]}</p>
  <div style="margin-top:8px">{seat_svg(seats, state)}</div>
  <div class="lv-legend"><span><b style="background:{BLUE}"></b>{L["free"]}</span><span><b style="background:{BLACK}"></b>{L["busy"]}</span></div>
</div>
<div class="lv-rule" style="direction:{L['dir']};text-align:{L['align']}">
  <p class="lv-step">{L["step3"]}</p>
  <div class="lv-boxes">{boxes}</div>
</div>"""


def side_html(L, seats, state):
    n = len(seats)
    free = state.count(False)
    occ = round(100 * (n - free) / n)
    return f"""<div class="lv-side" style="direction:{L['dir']};text-align:{L['align']}">
  <div class="lv-live"><i></i><span>{L["upd"]}: <strong>{L["now"]}</strong></span></div>
  <div class="sec" style="margin-top:22px"><strong>{L["occ_t"]}</strong><p>{occ}%</p></div>
  <div class="sec"><strong>{L["hours_t"]}</strong><p>{L["hours"]}</p></div>
  <div class="sec"><p><strong style="display:inline">{L["note_t"]}</strong> {L["note"]}</p></div></div>"""


NAV_JS = """(L) => {
  const ul = document.querySelector('#main-menu');
  const li = document.createElement('li'); li.className = 'main-menu-item'; li.id = 'live-overview-item';
  li.innerHTML = '<a href="#">' + L.menu + '</a>';
  const contact = [...ul.children].find(x => x.textContent.includes('יצירת קשר'));
  ul.insertBefore(li, contact || null);
}"""


def rect(pg, sel):
    return pg.evaluate("""(s)=>{const e=document.querySelector(s); if(!e) return null; const b=e.getBoundingClientRect();
        return {x:b.x,y:b.y,w:b.width,h:b.height}}""", sel)


def capture(lang, seats, states, out):
    L = STR[lang]
    meta = {"lang": lang, "files": {}}
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        pg = b.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=2)

        def shot(name):
            path = os.path.join(out, name)
            pg.mouse.move(1000, 1070)
            pg.wait_for_timeout(350)
            pg.screenshot(path=path)
            return name

        # --- homepage: before / after (new item) / hover
        pg.goto(HOME, wait_until="networkidle", timeout=60000)
        pg.wait_for_timeout(1500)
        pg.add_style_tag(content=".cc-window,#cookie-consent,.cookieconsent{display:none!important}")
        if lang == "he":
            meta["files"]["home_before"] = shot("home_before.png")
        pg.evaluate(NAV_JS, L)
        pg.wait_for_timeout(300)
        meta["files"]["home_after"] = shot(f"home_after_{lang}.png")
        meta["nav_item"] = rect(pg, "#live-overview-item a")
        pg.hover("#live-overview-item a")
        pg.wait_for_timeout(500)
        pg.screenshot(path=os.path.join(out, f"home_hover_{lang}.png"))
        meta["files"]["home_hover"] = f"home_hover_{lang}.png"

        # --- live overview page inside the site's own layout
        pg.goto(ROOMS, wait_until="networkidle", timeout=60000)
        pg.wait_for_timeout(1200)
        pg.add_style_tag(content=".cc-window,#cookie-consent,.cookieconsent{display:none!important}")
        pg.evaluate(NAV_JS, L)
        pg.evaluate("""() => {
          const cur = [...document.querySelectorAll('#main-menu a')].find(a => a.getAttribute('aria-current') === 'page');
          if (cur) cur.removeAttribute('aria-current');
          document.querySelector('#live-overview-item a').setAttribute('aria-current', 'page');
        }""")
        pg.evaluate("""(L) => {
          const t = document.querySelector('.libraries-nav-title'); if (t) t.textContent = L.nav_title;
          const subs = document.querySelectorAll('.libraries-menu-item');
          if (subs[0]) {
            subs[0].querySelector('.libraries-submenu-title').textContent = L.nav_group;
            const a = subs[0].querySelectorAll('a'); if (a[0]) a[0].textContent = L.nav_a; if (a[1]) a[1].textContent = L.nav_b;
            if (a[0]) a[0].setAttribute('aria-current', 'page'); if (a[1]) a[1].removeAttribute('aria-current');
          }
          if (subs[1]) subs[1].remove(); if (subs[2]) subs[2].remove();
        }""", L)
        for k, st in enumerate(states):
            pg.evaluate("""([m, s]) => {
              document.querySelector('.library-content-main').innerHTML = m;
              document.querySelector('.library-content-sidebar').innerHTML = s;
              document.documentElement.scrollTop = 0;
            }""", [main_html(L, seats, st), side_html(L, seats, st)])
            pg.wait_for_timeout(400)
            if k == 0:
                meta["big"] = rect(pg, "#lv-big")
                meta["map"] = rect(pg, ".lv-rule svg")
            meta["files"][f"live_{k}"] = shot(f"live_{lang}_{k}.png")
        b.close()
    with open(os.path.join(out, f"meta_{lang}.json"), "w") as f:
        json.dump(meta, f, indent=1)
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seats", required=True)
    ap.add_argument("--out", default="business/assets/ariela")
    ap.add_argument("--states", default="23,21", help="comma list: number of FREE seats for each page state")
    ap.add_argument("--langs", default="he,en")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    seats = json.load(open(args.seats))["seats"]
    # the same seat layout as the video: first k seats (in the video's order) are free in the later state
    import pickle
    pk = os.environ.get("STATES_PKL")
    if pk:
        _, st, _ = pickle.load(open(pk, "rb"))
        wanted = [int(x) for x in args.states.split(",")]
        states = []
        for w in wanted:
            states.append(next(s for s in st if s.count(False) == w))
    else:
        states = [[i >= (len(seats) - int(w)) for i in range(len(seats))] for w in args.states.split(",")]
    for lang in args.langs.split(","):
        capture(lang, seats, states, args.out)
        print("captured", lang)


if __name__ == "__main__":
    main()
