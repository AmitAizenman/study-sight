"""Capture a concept mock-up of a "Live availability" space inside the Mazeh 9 (Tel Aviv-Yafo youth house) site.

Loads the real public page (coing.co/TLV_mazeh9) in headless Chrome, injects one new tile in the row of
spaces plus a seat-availability page that follows the site's own look (Heebo, teal/pink, rounded cards),
and saves screenshots + meta for business.commercial (--site-assets).

  python -m business.captures.mazeh9_capture --seats configs/seats/classroom.json --out business/assets/mazeh9 --states 23,21

Nothing is submitted to the site; the changes exist only in the local browser session.
Output is a CONCEPT mock-up, not the real site. Same output layout as ariela_capture.py.
"""
import argparse
import json
import os
import pickle

from playwright.sync_api import sync_playwright

HOME = "https://www.coing.co/TLV_mazeh9"
SHOW_URL, LIVE_URL = "coing.co/TLV_mazeh9", "coing.co/TLV_mazeh9/live-overview"
TEAL, PINK, GREY, INK = "#185766", "#fd7184", "#d9dee0", "#4a4a4a"
ACCENT_BGR = [132, 113, 253]  # PINK as BGR, used by commercial.py for the highlight rings

STR = {
    "he": dict(
        dir="rtl", tile="זמינות חיה", title="זמינות מושבים בזמן אמת",
        intro="כמה מושבים פנויים עכשיו במרחבי הלמידה והעבודה. המידע מתעדכן אוטומטית.",
        avail="פנויים עכשיו", of="מתוך {n} מושבים", free="פנוי", busy="תפוס", map="מפת מושבים",
        free_now="מושבים פנויים כרגע", more="עוד {n}", live="חי", upd="עודכן עכשיו",
        note_t="שימו לב:", note="המידע מתעדכן אוטומטית. לא נשמרות תמונות, רק מצב המושבים."),
    "en": dict(
        dir="ltr", tile="Live availability", title="Live seat availability",
        intro="How many seats are free right now in the study and work spaces. Updated automatically.",
        avail="Free right now", of="of {n} seats", free="Free", busy="Occupied", map="Seat map",
        free_now="Free seats right now", more="+{n} more", live="Live", upd="Updated just now",
        note_t="Note:", note="Updates automatically. No images are stored, only seat status."),
}

# hide the site's accessibility button so it never sits on top of the demo
CSS = f"""
<style>
.uwy,[class*="userway"],[id*="userway"],[data-uw-rm-ignore],.uw-s10-tooltip{{display:none!important}}
#live-tile .community-item-image{{transition:transform .25s ease,box-shadow .25s ease}}
#live-tile a:hover .community-item-image{{transform:translateY(-6px);box-shadow:0 14px 28px rgba(24,87,102,.35)}}
#lv{{width:1250px;margin:0 auto;padding-top:100px;font-family:Heebo,Poppins,sans-serif;color:{INK}}}
#lv h1{{font-size:46px;font-weight:600;margin:0;line-height:1.15}}
#lv .lv-intro{{font-size:22px;margin:10px 0 26px}}
#lv .lv-row{{display:flex;gap:24px}}
#lv .lv-card{{background:#fff;border-radius:20px;box-shadow:0 2px 18px rgba(0,0,0,.10);padding:26px 30px}}
#lv .lv-count{{flex:1}}
#lv .lv-side{{width:330px;display:flex;flex-direction:column;justify-content:space-between}}
#lv .lv-label{{font-size:22px;font-weight:600;color:{TEAL}}}
#lv .lv-bigrow{{display:flex;align-items:flex-end;gap:20px;margin-top:2px}}
#lv #lv-big{{font-size:150px;line-height:1;font-weight:700;color:{PINK}}}
#lv .lv-of{{font-size:28px;padding-bottom:20px}}
#lv .lv-bar{{height:10px;border-radius:6px;background:{GREY};overflow:hidden;margin-top:6px}}
#lv .lv-bar i{{display:block;height:100%;background:{TEAL};border-radius:6px}}
#lv .lv-legend{{display:flex;gap:26px;margin-top:12px;font-size:18px}}
#lv .lv-legend b{{display:inline-block;width:14px;height:14px;border-radius:4px;margin:0 8px;vertical-align:-1px}}
#lv .lv-live{{display:flex;align-items:center;gap:12px;font-size:22px;font-weight:600}}
#lv .lv-live i{{width:14px;height:14px;border-radius:50%;background:{PINK};display:inline-block}}
#lv .lv-side p{{margin:0;font-size:18px;line-height:1.4}}
#lv .lv-mapcard{{margin-top:24px}}
#lv .lv-mapcard svg{{display:block;margin:14px auto 0}}
#lv .lv-boxes{{display:flex;flex-wrap:wrap;gap:10px;margin-top:14px}}
#lv .lv-boxes span{{min-width:52px;height:44px;padding:0 12px;border-radius:12px;border:1px solid {GREY};
  display:flex;align-items:center;justify-content:center;font-size:18px;font-weight:600}}
#lv .lv-boxes span.f{{background:{TEAL};border-color:{TEAL};color:#fff}}
</style>
"""

# the new tile's picture: the Study Sight seat-grid mark on the site's teal
TILE_IMG = ("data:image/svg+xml;utf8," +
            "<svg xmlns='http://www.w3.org/2000/svg' width='306' height='336' viewBox='0 0 306 336'>"
            f"<rect width='306' height='336' fill='{TEAL.replace('#', '%23')}'/>" +
            "".join(
                f"<rect x='{58 + c * 66}' y='{70 + r * 66}' width='54' height='54' rx='14' "
                f"fill='{'%23fd7184' if (r, c) in ((0, 1), (1, 1), (2, 0), (1, 2)) else 'white'}' "
                f"fill-opacity='{1 if (r, c) in ((0, 1), (1, 1), (2, 0), (1, 2)) else 0.85}'/>"
                for r in range(3) for c in range(3)) +
            "</svg>")


def seat_svg(seats, state, width=1100, height=330):
    xs = [p[0] for s in seats for p in s["polygon"]]
    ys = [p[1] for s in seats for p in s["polygon"]]
    mnx, mny, mxx, mxy = min(xs), min(ys), max(xs), max(ys)
    sc = min(width / (mxx - mnx), height / (mxy - mny))
    ox, oy = (width - (mxx - mnx) * sc) / 2, (height - (mxy - mny) * sc) / 2
    polys = []
    for s, occ in zip(seats, state):
        pts = " ".join(f"{(x - mnx) * sc + ox:.1f},{(y - mny) * sc + oy:.1f}" for x, y in s["polygon"])
        polys.append(f'<polygon points="{pts}" fill="{GREY if occ else TEAL}" stroke="#fff" stroke-width="2"/>')
    return f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}">{"".join(polys)}</svg>'


def page_html(L, seats, state):
    n = len(seats)
    free_ids = [s["id"] for s, o in zip(seats, state) if not o]
    free = len(free_ids)
    shown = free_ids[:11] if free > 12 else free_ids
    boxes = "".join(f'<span class="f">{i}</span>' for i in shown)
    if free > 12:
        boxes += f'<span>{L["more"].format(n=free - 11)}</span>'
    return f"""{CSS}
<div id="lv" dir="{L['dir']}">
  <h1>{L["title"]}</h1>
  <p class="lv-intro">{L["intro"]}</p>
  <div class="lv-row">
    <div class="lv-card lv-count">
      <div class="lv-label">{L["avail"]}</div>
      <div class="lv-bigrow"><span id="lv-big">{free}</span><span class="lv-of">{L["of"].format(n=n)}</span></div>
      <div class="lv-bar"><i style="width:{free / n * 100:.1f}%"></i></div>
      <div class="lv-legend"><span><b style="background:{TEAL}"></b>{L["free"]}</span><span><b style="background:{GREY}"></b>{L["busy"]}</span></div>
    </div>
    <div class="lv-card lv-side">
      <div class="lv-live"><i></i>{L["live"]} · {L["upd"]}</div>
      <p><strong>{L["note_t"]}</strong> {L["note"]}</p>
    </div>
  </div>
  <div class="lv-card lv-mapcard">
    <div class="lv-label">{L["map"]}</div>
    {seat_svg(seats, state)}
  </div>
  <div class="lv-boxes">{boxes}</div>
</div>"""


ADD_TILE_JS = """([label, img]) => {
  const ul = document.querySelector('.communities-list');
  const li = ul.querySelector('li').cloneNode(true);
  li.id = 'live-tile';
  li.removeAttribute('data-key');
  const a = li.querySelector('a'); a.href = '#';
  li.querySelector('.community-item-image').style.backgroundImage = 'url("' + img + '")';
  li.querySelector('.h3').textContent = label;
  ul.insertBefore(li, ul.firstChild);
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

        def load_home():
            pg.goto(HOME, wait_until="networkidle", timeout=60000)
            pg.wait_for_timeout(1500)
            pg.add_style_tag(content=CSS.replace("<style>", "").replace("</style>", ""))

        # --- home: before / after (new tile) / hover
        load_home()
        if lang == "he":
            meta["files"]["home_before"] = shot("home_before.png")
        pg.evaluate(ADD_TILE_JS, [L["tile"], TILE_IMG])
        pg.wait_for_timeout(400)
        meta["files"]["home_after"] = shot(f"home_after_{lang}.png")
        meta["nav_item"] = rect(pg, "#live-tile a")
        pg.hover("#live-tile a")
        pg.wait_for_timeout(500)
        pg.screenshot(path=os.path.join(out, f"home_hover_{lang}.png"))
        meta["files"]["home_hover"] = f"home_hover_{lang}.png"

        # --- the live page, inside the site's own header/layout
        load_home()
        for k, st in enumerate(states):
            pg.evaluate("""(h) => {
              // keep the site's own header; replace everything below it
              const cv = document.querySelector('.communities-view');
              const head = cv.querySelector('.page-header');
              [...cv.children].forEach(c => { if (c !== head && !c.contains(head)) c.remove(); });
              if (head && head.parentElement !== cv) {  // header nested: drop its following siblings instead
                let n = head.parentElement; while (n.nextSibling) n.nextSibling.remove();
              }
              cv.insertAdjacentHTML('beforeend', h);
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
    ap.add_argument("--out", default="business/assets/mazeh9")
    ap.add_argument("--states", default="23,21", help="comma list: number of FREE seats for each page state")
    ap.add_argument("--cache", help="the --cache file written by commercial.py: page states are taken from the video's own run")
    ap.add_argument("--langs", default="he,en")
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
                have = sorted({s.count(False) for s in st})
                raise SystemExit(f"the video never shows {w} free seats; pick from {have}")
            states.append(hit)
    else:
        states = [[i >= (len(seats) - w) for i in range(len(seats))] for w in wanted]
    for lang in args.langs.split(","):
        capture(lang, seats, states, args.out)
        print("captured", lang)


if __name__ == "__main__":
    main()
