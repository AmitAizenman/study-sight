"""Fast-paced commercial: animated logo -> live camera + dashboard -> zoom out with
feature text -> "what you will see" product dashboard (browser + phone) -> logo end card.
Uses the same detection/dashboard renderer as the pitch video.

  python -m business.commercial --source video.mp4 --seats configs/seats/classroom.json --out commercial.mp4
  python -m business.commercial ... --lang he --logo logo.png --brand "Your Brand" --copy commercial_text.json
  python -m business.commercial ... --stills 1.5,5,9,17   # write PNG stills instead of a video (fast preview)

Heads are pixelated by default; use --no-blur only for footage you may show.
"""
import argparse
import json
import math
import os
import pickle
import subprocess
import tempfile

import cv2
import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw

from business import pitch_video as mp

W, H, FPS = 1920, 1080, 30
DURATION = 24.8
CROP = (110, 1060, 20, 1900)  # y0, y1, x0, x1 of the dashboard composite (drops the header strip)

# timeline (seconds)
T_DASH_IN, T_ZOOM0, T_ZOOM1 = 3.0, 6.7, 8.7
T_COPY_FADE = 14.6          # feature text fades 14.6 -> 15.2
T_DASH_FADE = 14.4          # camera+dashboard fades 14.4 -> 15.4
T_UI0, T_UI1 = 15.1, 20.5   # product dashboard scene (exit fade in the last 0.7 s); main() moves it to the end
T_UI_SRC = 15.1             # time of the source clip the dashboard scene starts from (its live seat states)
T_LOGO = 20.6               # end card
SITE = None                 # website-demo assets (set in main when --site-assets is given)
SHOW_CONCEPT = False        # small 'Concept preview' tag on the website-demo scene (off by default)
T_SITE0, T_SITE_LEN = 20.3, 11.8
PRIVACY = True              # 'privacy and security' slide before the end card (turn off with --no-privacy)
T_PRIV0, T_PRIV_LEN = 0.0, 7.2  # set in main() once the earlier scenes are known

# palette (BGR)
SKY, MINT, INDIGO = (252, 211, 125), (153, 211, 52), (248, 140, 129)
WHITE, MUTED_T, SLATE = (249, 245, 241), (184, 163, 148), (120, 96, 74)
UI_BG, UI_CARD, UI_LINE = (22, 15, 11), (38, 27, 19), (62, 48, 37)


def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def prog(t, t0, t1):
    return clamp((t - t0) / (t1 - t0))


def e_out(p):
    return 1 - (1 - p) ** 3


def e_in(p):
    return p ** 3


def e_io(p):
    return 4 * p ** 3 if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2


def e_back(p):
    c1 = 1.70158
    c3 = c1 + 1
    return 1 + c3 * (p - 1) ** 3 + c1 * (p - 1) ** 2


def lerp(a, b, p):
    return a + (b - a) * p


def lerp_col(c1, c2, p):
    return tuple(int(lerp(a, b, p)) for a, b in zip(c1, c2))


# ---- background ------------------------------------------------------------------
def make_background():
    pad = 240
    h, w = H + pad, W + pad
    yy = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    top, bot = np.array((22, 12, 7), np.float32), np.array((40, 24, 14), np.float32)
    bg = (top * (1 - yy) + bot * yy)[:, None, :].repeat(w, axis=1)
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)

    def blob(cx, cy, sig, col, strength):
        g = np.exp(-(((xs - cx) ** 2 + (ys - cy) ** 2) / (2 * sig ** 2)))
        return g[..., None] * np.array(col, np.float32) * strength

    bg += blob(w * 0.22, h * 0.28, 330, (230, 110, 40), 0.55)   # blue glow
    bg += blob(w * 0.82, h * 0.78, 380, (200, 90, 120), 0.45)   # violet glow
    bg += blob(w * 0.60, h * 0.15, 260, (150, 200, 40), 0.18)   # mint accent
    return np.clip(bg, 0, 255).astype(np.uint8)


_BG = None
_VIG = None


def background(t):
    global _BG, _VIG
    if _BG is None:
        _BG = make_background()
        ys, xs = np.mgrid[0:H, 0:W].astype(np.float32)
        d = np.sqrt(((xs - W / 2) / (W / 2)) ** 2 + ((ys - H / 2) / (H / 2)) ** 2)
        _VIG = (1.0 - 0.38 * np.clip(d - 0.35, 0, 1) ** 1.4)[..., None]
    ox = int(120 + 70 * math.sin(t * 0.45))
    oy = int(120 + 45 * math.cos(t * 0.37))
    crop = _BG[oy:oy + H, ox:ox + W].astype(np.float32) * _VIG
    return crop.astype(np.uint8)


# ---- compositing helpers -----------------------------------------------------------
def paste_rgba(fr, rgba, x, y, a=1.0):
    FH, FW = fr.shape[:2]
    h, w = rgba.shape[:2]
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, FW), min(y + h, FH)
    if x1 <= x0 or y1 <= y0 or a <= 0:
        return
    sub = rgba[y0 - y:y1 - y, x0 - x:x1 - x]
    al = sub[..., 3:4].astype(np.float32) / 255.0 * a
    rgb = sub[..., [2, 1, 0]].astype(np.float32)
    roi = fr[y0:y1, x0:x1]
    roi[:] = (roi * (1 - al) + rgb * al).astype(np.uint8)


_DUMMY = ImageDraw.Draw(Image.new("RGB", (4, 4)))


def text_rgba(text, size, color, bold=False, weight=None, right=False):
    w = int(mp.text_width(_DUMMY, text, size, bold, weight)) + 12
    h = int(size * 1.55)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    mp.put_text(d, (w - 6) if right else 6, 0, text, size, color, bold=bold, right=right, weight=weight)
    return np.array(img), w


def blit_text(fr, x, y, text, size, color, a=1.0, bold=False, weight=None, right=False, dy=0, reveal=None):
    """Draw text; `reveal` (0..1) wipes it in from its reading-start edge."""
    if a <= 0:
        return 0
    rgba, w = text_rgba(text, size, color, bold, weight, right)
    if reveal is not None and reveal < 1:
        xs = np.arange(w, dtype=np.float32)
        edge = 70.0
        pos = reveal * (w + edge)
        ramp = np.clip((pos - (w - 1 - xs if right else xs)) / edge, 0, 1)
        rgba = rgba.copy()
        rgba[..., 3] = (rgba[..., 3] * ramp[None, :]).astype(np.uint8)
    px = x - w + 6 if right else x - 6
    paste_rgba(fr, rgba, int(px), int(y + dy), a)
    return w


def centered_text(fr, cx, y, text, size, color, a=1.0, bold=False, weight=None):
    w = mp.text_width(_DUMMY, text, size, bold, weight)
    blit_text(fr, cx - w / 2, y, text, size, color, a, bold=bold, weight=weight)


# ---- logo ----------------------------------------------------------------------------
LOGO = None  # optional BGRA image
BRAND = "Study Sight"
TAGLINE = "Every seat. In real time."
OCC_PATTERN = {0, 4, 5, 8}


def draw_mark(fr, cx, cy, tl, a=1.0, cell=54, gap=14):
    step = cell + gap
    order = [(r, c) for r in range(3) for c in range(3)]
    for idx, (r, c) in enumerate(order):
        delay = 0.07 * (r + c)
        p = prog(tl, delay, delay + 0.5)
        if p <= 0:
            continue
        sc = max(e_back(p), 0)
        size = int(cell * sc)
        if size < 3:
            continue
        shift = prog(tl, 1.15 + 0.06 * (r + c), 1.55 + 0.06 * (r + c))
        target = INDIGO if idx in OCC_PATTERN else MINT
        col = lerp_col(SLATE, target, e_out(shift))
        x = int(cx + (c - 1) * step - size / 2)
        y = int(cy + (r - 1) * step - size / 2)
        mp.blend_rr(fr, x, y, size, size, max(int(size * 0.28), 2), col, a)
    pr = prog(tl, 1.8, 2.7)  # soft pulse ring
    if 0 < pr < 1:
        ov = fr.copy()
        cv2.circle(ov, (int(cx), int(cy)), int(lerp(100, 175, e_out(pr))), SKY, 2, cv2.LINE_AA)
        k = (1 - pr) * 0.45 * a
        fr[:] = (fr * (1 - k) + ov * k).astype(np.uint8)


def draw_logo(fr, tl, a=1.0, ox=0.0, oy=0.0):
    """Animated logo centred on the frame. tl = local time (s)."""
    cx, cy = W / 2 + ox, H / 2 - 40 + oy
    if LOGO is not None:
        p = prog(tl, 0.0, 0.9)
        sc = lerp(0.82, 1.0, e_back(p)) if p > 0 else 0
        lh = int(240 * sc)
        if lh > 2:
            lw = int(LOGO.shape[1] * lh / LOGO.shape[0])
            img = cv2.resize(LOGO, (lw, lh), interpolation=cv2.INTER_AREA)
            rgba = np.dstack([img[..., 2], img[..., 1], img[..., 0], img[..., 3]])
            paste_rgba(fr, rgba, int(cx - lw / 2), int(cy - lh / 2), a * e_out(p))
        gap_y = 150
    else:
        mark_w = 3 * 54 + 2 * 14
        wm_w = mp.text_width(_DUMMY, BRAND, 112, True)
        total = mark_w + 48 + wm_w
        left = cx - total / 2
        draw_mark(fr, left + mark_w / 2, cy, tl, a)
        pw = prog(tl, 0.9, 1.9)
        blit_text(fr, left + mark_w + 48 - 30 * (1 - e_out(pw)), cy - 78, BRAND, 112, WHITE, a * e_out(min(pw * 1.6, 1)),
                  bold=True, reveal=e_out(pw))
        gap_y = 130
    pt = prog(tl, 1.8, 2.6)
    tag_w = mp.text_width(_DUMMY, TAGLINE, 36)
    blit_text(fr, cx - tag_w / 2, cy + gap_y, TAGLINE, 36, MUTED_T, a * e_out(pt), dy=14 * (1 - e_out(pt)))


# ---- warped layers (dashboard composite, browser window, phone) -----------------------
def rounded_alpha(w, h, r=28):
    return mp.rr_mask(w, h, r)


def warp_layer(fr, img, s, cx, cy, tilt, a, radius=28, glow=0.30):
    """Scale `img` by s, centre it at (cx, cy) with a mild perspective tilt, round its corners, add a soft glow."""
    if a <= 0 or s <= 0:
        return
    if s < 0.95:  # pre-shrink with area averaging (the perspective warp itself only does bilinear)
        img = cv2.resize(img, (int(img.shape[1] * s), int(img.shape[0] * s)), interpolation=cv2.INTER_AREA)
        radius = max(int(radius * s), 6)
        s = 1.0
    h, w = img.shape[:2]
    sw, sh = w * s, h * s
    dst = np.float32([[cx - sw / 2, cy - sh / 2 * (1 + tilt)], [cx + sw / 2, cy - sh / 2 * (1 - tilt)],
                      [cx + sw / 2, cy + sh / 2 * (1 - tilt)], [cx - sw / 2, cy + sh / 2 * (1 + tilt)]])
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    M = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(img, M, (W, H), flags=cv2.INTER_LINEAR)
    mask = cv2.warpPerspective(rounded_alpha(w, h, radius), M, (W, H), flags=cv2.INTER_LINEAR)
    if glow > 0:
        g = cv2.GaussianBlur(mask, (0, 0), 34) * glow * a
        fr[:] = (fr * (1 - g[..., None]) + np.array((255, 170, 90), np.float32) * g[..., None]).astype(np.uint8)
    m = (mask * a)[..., None]
    fr[:] = (fr * (1 - m) + warped * m).astype(np.uint8)


# ---- copy -----------------------------------------------------------------------------
COPY = {
    "en": dict(h1="See every seat.", h2="In real time.",
               rows=[("Real-time recognition", "Detects people and updates availability every second."),
                     ("Live availability", "Free or occupied, seat by seat, on any screen."),
                     ("Works with your cameras", "Standard fixed cameras. No special hardware."),
                     ("Private by design", "Stores seat status only, never images.")],
               closing="Know every seat. Instantly.", tagline="Every seat. In real time.",
               ui_label="YOUR LIVE DASHBOARD", ui_title="One glance. Every seat.",
               ui_bar="Study area · Live", ui_avail="AVAILABLE NOW", ui_of="of {n} seats", ui_free_now="FREE RIGHT NOW",
               ui_map="SEAT MAP", ui_live="Live", ui_free="Free", ui_busy="Occupied", ui_none="Fully occupied",
               ui_more="+{n} more", ui_sub="Live availability", ui_free_seats="free seats",
               ui_sub1="Students across the city can see it, before they even leave home.",
               site_p1=("ON YOUR WEBSITE", "Your site, as it looks today."),
               site_p2=("ONE NEW CATEGORY", "Live overview, added to your menu."),
               site_p3=("INSIDE YOUR SITE", "Live availability, in your own look."),
               site_concept="Concept preview, not the live site",
               ui_chips=["On any phone or computer", "Updated every second", "Find a free seat before you go"],
               priv_label="PRIVACY AND SECURITY", priv_title="Everything stays with you.",
               priv_sub="No video ever leaves the library.",
               priv_cards=[("It all happens on site", ["The system runs on one computer", "inside your library. No video is", "sent out, anywhere."]),
                           ("No pictures are kept", ["It stores one thing only: is the", "seat free or taken. No recordings,", "and no idea who is sitting."]),
                           ("Used around the world", ["Similar solutions are already", "in use in many places", "around the world."])],
               priv_close="Only the seat status (free or taken) reaches your website.",
               priv_src="Reference: Sensors (MDPI) 2020, 20(13), 3716 · mdpi.com/1424-8220/20/13/3716"),
    "he": dict(h1="רואים כל מושב.", h2="בזמן אמת.",
               rows=[("זיהוי בזמן אמת", "מזהה אנשים ומעדכן זמינות בכל שנייה."),
                     ("זמינות חיה", "פנוי או תפוס, מושב אחר מושב, בכל מסך."),
                     ("עובד עם המצלמות שלכם", "מצלמות קבועות רגילות. בלי חומרה מיוחדת."),
                     ("פרטיות מובנית", "נשמר רק מצב המושב — אף פעם לא תמונות.")],
               closing="יודעים כל מושב. מיד.", tagline="כל מושב. בזמן אמת.",
               ui_label="הדשבורד החי שלכם", ui_title="מבט אחד. כל מושב.",
               ui_bar="אזור לימוד · חי", ui_avail="פנויים עכשיו", ui_of="מתוך {n} מושבים", ui_free_now="פנוי כרגע",
               ui_map="מפת מושבים", ui_live="חי", ui_free="פנוי", ui_busy="תפוס", ui_none="הכול תפוס",
               ui_more="עוד {n}", ui_sub="זמינות בזמן אמת", ui_free_seats="מושבים פנויים",
               ui_sub1="סטודנטים בכל העיר רואים אותו, עוד לפני שיוצאים מהבית.",
               site_p1=("באתר שלכם", "האתר שלכם, כפי שהוא היום."),
               site_p2=("קטגוריה חדשה אחת", "סקירה חיה, בתפריט שלכם."),
               site_p3=("בתוך האתר שלכם", "זמינות בזמן אמת, בעיצוב שלכם."),
               site_concept="הדמיה, לא האתר הפעיל",
               ui_chips=["בכל טלפון או מחשב", "מתעדכן בכל שנייה", "מוצאים מושב פנוי לפני שיוצאים"],
               priv_label="פרטיות ואבטחה", priv_title="הכול נשאר אצלכם.",
               priv_sub="אף סרטון לא יוצא מהספרייה.",
               priv_cards=[("הכול קורה אצלכם", ["המערכת פועלת על מחשב אחד", "בתוך הספרייה. שום סרטון", "לא נשלח החוצה, לשום מקום."]),
                           ("לא שומרים תמונות", ["נשמר רק דבר אחד: האם המושב", "פנוי או תפוס. בלי הקלטות,", "ובלי לדעת מי יושב."]),
                           ("בשימוש בכל העולם", ["פתרונות כאלה כבר בשימוש", "במקומות רבים", "ברחבי העולם."])],
               priv_close="רק מצב המושבים (פנוי או תפוס) מגיע לאתר שלכם.",
               priv_src="מקור: Sensors (MDPI) 2020, 20(13), 3716 · mdpi.com/1424-8220/20/13/3716"),
}
ROW_COLORS = [MINT, INDIGO, SKY, MINT]


def draw_copy(fr, t, rtl, C):
    x = 680 if rtl else 1240  # text edge (right edge when rtl)
    right = rtl

    def rise(t0, dur=0.55):
        p = prog(t, t0, t0 + dur)
        return e_out(p), 26 * (1 - e_out(p))

    a, dy = rise(7.5)
    blit_text(fr, x, 186, C["h1"], 78, WHITE, a, bold=True, right=right, dy=dy)
    a, dy = rise(7.85)
    blit_text(fr, x, 276, C["h2"], 78, SKY, a, bold=True, right=right, dy=dy)
    bar = e_out(prog(t, 8.3, 8.9))
    if bar > 0:
        bw = int(150 * bar)
        bx = x - bw if rtl else x
        mp.blend_rr(fr, bx, 392, max(bw, 2), 6, 3, SKY, 1.0)
    for i, (title, sub) in enumerate(C["rows"]):
        t0 = 8.7 + 0.85 * i
        a, dy = rise(t0)
        ry = 450 + i * 128
        dot_x = x - 8 if rtl else x + 8
        if a > 0:
            ov = fr.copy()
            cv2.circle(ov, (dot_x, ry + 22), int(10 * (0.6 + 0.4 * a)), ROW_COLORS[i], -1, cv2.LINE_AA)
            fr[:] = (fr * (1 - a) + ov * a).astype(np.uint8)
        tx = x - 36 if rtl else x + 36
        blit_text(fr, tx, ry, title, 34, WHITE, a, bold=True, right=right, dy=dy)
        blit_text(fr, tx, ry + 48, sub, 23, MUTED_T, a * 0.95, right=right, dy=dy)
    a, dy = rise(12.6, 0.7)
    blit_text(fr, x, 972, C["closing"], 40, WHITE, a * (1 - e_io(prog(t, 14.6, 15.2))), bold=True, right=right, dy=dy)


# ---- the product dashboard the customer sees (browser window + phone) --------------------
SEATS = []


def seat_map(img, state, x, y, w, h, line=2):
    allp = np.array([p for s in SEATS for p in s["polygon"]], float)
    mn, mx = allp.min(axis=0), allp.max(axis=0)
    sc = min(w / (mx[0] - mn[0]), h / (mx[1] - mn[1]))
    ox = x + (w - (mx[0] - mn[0]) * sc) / 2
    oy = y + (h - (mx[1] - mn[1]) * sc) / 2
    polys = [((np.array(s["polygon"], float) - mn) * sc + [ox, oy]).astype(np.int32) for s in SEATS]
    ov = img.copy()
    for pts, occ in zip(polys, state):
        cv2.fillPoly(ov, [pts], INDIGO if occ else MINT)
    img[:] = cv2.addWeighted(ov, 0.62, img, 0.38, 0)
    for pts, occ in zip(polys, state):
        cv2.polylines(img, [pts], True, INDIGO if occ else MINT, line, cv2.LINE_AA)


def ui_text(img, x, y, text, size, color, bold=False, weight=None, right=False, a=1.0):
    blit_text(img, x, y, text, size, color, a, bold=bold, weight=weight, right=right)


def ui_window(state, C, rtl):
    """1280x720 browser window with the customer-facing dashboard."""
    Wd, Hd = 1280, 720
    img = np.full((Hd, Wd, 3), UI_BG, np.uint8)
    n = len(state)
    free = state.count(False)
    # chrome bar
    cv2.rectangle(img, (0, 0), (Wd, 52), (44, 33, 25), -1)
    for i, col in enumerate(((87, 95, 255), (46, 188, 254), (64, 200, 40))):
        cv2.circle(img, ((Wd - 26 - 22 * i) if rtl else (26 + 22 * i), 26), 7, col, -1, cv2.LINE_AA)
    mp.blend_rr(img, 440, 11, 400, 30, 15, (60, 47, 36))
    centered_text(img, Wd / 2, 14, C["ui_bar"], 16, MUTED_T)

    def col(x_ltr, w):  # mirror columns for right-to-left
        return Wd - x_ltr - w if rtl else x_ltr

    def edge(cx, cw, pad=28):  # text start edge inside a card + alignment
        return (cx + cw - pad, True) if rtl else (cx + pad, False)

    lw, rw = 388, 804
    lx, rx = col(32, lw), col(444, rw)
    # left top card: counter
    mp.blend_rr(img, lx, 76, lw, 300, 26, UI_CARD)
    ex, rgt = edge(lx, lw)
    ui_text(img, ex, 98, C["ui_avail"], 15, MUTED_T, bold=True, right=rgt)
    live_x = (lx + 28) if rtl else (lx + lw - 28)
    cv2.circle(img, (live_x + (0 if rtl else -64), 108), 6, MINT, -1, cv2.LINE_AA)
    ui_text(img, live_x + (18 if rtl else -50), 96, C["ui_live"], 17, WHITE, bold=True, right=False)
    big = mp.font(120, True, "Light")
    num = str(free)
    nw = _DUMMY.textlength(num, font=big)
    nimg = Image.new("RGBA", (int(nw) + 12, 170), (0, 0, 0, 0))
    ImageDraw.Draw(nimg).text((6, 0), num, font=big, fill=(MINT[2], MINT[1], MINT[0]))
    paste_rgba(img, np.array(nimg), int((ex - nw - 6) if rgt else ex - 6), 118)
    of_txt = C["ui_of"].format(n=n)
    if rgt:
        ui_text(img, ex - nw - 18, 190, of_txt, 24, MUTED_T, right=True)
    else:
        ui_text(img, ex + nw + 18, 190, of_txt, 24, MUTED_T)
    bx, bw = lx + 28, lw - 56
    mp.blend_rr(img, bx, 322, bw, 12, 6, UI_LINE)
    fw = int(bw * (n - free) / n)
    if fw >= 12:
        mp.blend_rr(img, (bx + bw - fw) if rtl else bx, 322, fw, 12, 6, INDIGO)
    # left bottom card: free seats
    mp.blend_rr(img, lx, 396, lw, 292, 26, UI_CARD)
    ui_text(img, ex, 418, C["ui_free_now"], 15, MUTED_T, bold=True, right=rgt)
    free_ids = [s["id"] for s, o in zip(SEATS, state) if not o]
    if not free_ids:
        ui_text(img, ex, 520, C["ui_none"], 26, MUTED_T, right=rgt)
    else:
        shown = free_ids[:12] if len(free_ids) <= 12 else free_ids[:11]
        labels = list(shown) + ([C["ui_more"].format(n=len(free_ids) - 11)] if len(free_ids) > 12 else [])
        cw_, ch_, gp = 104, 44, 12
        for i, lab in enumerate(labels):
            r_, c_ = divmod(i, 3)
            cx_ = (lx + lw - 28 - cw_ - c_ * (cw_ + gp)) if rtl else (lx + 28 + c_ * (cw_ + gp))
            cy_ = 462 + r_ * 56
            mp.blend_rr(img, cx_, cy_, cw_, ch_, 14, MINT, 0.16)
            centered_text(img, cx_ + cw_ / 2, cy_ + 9, lab, 19, MINT, bold=True)
    # right card: seat map
    mp.blend_rr(img, rx, 76, rw, 612, 26, UI_CARD)
    ex2, rgt2 = edge(rx, rw)
    ui_text(img, ex2, 98, C["ui_map"], 15, MUTED_T, bold=True, right=rgt2)
    seat_map(img, state, rx + 36, 140, rw - 72, 470)
    lg_y = 646
    items = [(MINT, C["ui_free"]), (INDIGO, C["ui_busy"])]
    pos = ex2
    for colr, lab in items:
        wlab = mp.text_width(_DUMMY, lab, 18)
        if rgt2:
            cv2.circle(img, (int(pos - 7), lg_y + 12), 7, colr, -1, cv2.LINE_AA)
            ui_text(img, pos - 24, lg_y, lab, 18, MUTED_T, right=True)
            pos -= 24 + wlab + 28
        else:
            cv2.circle(img, (int(pos + 7), lg_y + 12), 7, colr, -1, cv2.LINE_AA)
            ui_text(img, pos + 24, lg_y, lab, 18, MUTED_T)
            pos += 24 + wlab + 28
    return img


def ui_phone(state, C, rtl):
    """330x680 phone screen inside a bezel."""
    Wp, Hp = 330, 680
    bez = np.full((Hp, Wp, 3), (88, 78, 70), np.uint8)
    scr = np.full((Hp - 16, Wp - 16, 3), UI_BG, np.uint8)
    sw_, sh_ = scr.shape[1], scr.shape[0]
    n, free = len(state), state.count(False)
    mp.blend_rr(scr, sw_ // 2 - 55, 12, 110, 28, 14, (10, 8, 6))  # notch
    ex, rgt = (sw_ - 22, True) if rtl else (22, False)
    ui_text(scr, ex, 62, C["ui_bar"].split(" ·")[0] if "·" in C["ui_bar"] else C["ui_bar"], 22, WHITE, bold=True, right=rgt)
    ui_text(scr, ex, 94, C["ui_sub"], 15, MUTED_T, right=rgt)
    mp.blend_rr(scr, 16, 128, sw_ - 32, 190, 24, UI_CARD)
    big = mp.font(92, True, "Light")
    num = str(free)
    nw = _DUMMY.textlength(num, font=big)
    nimg = Image.new("RGBA", (int(nw) + 12, 130), (0, 0, 0, 0))
    ImageDraw.Draw(nimg).text((6, 0), num, font=big, fill=(MINT[2], MINT[1], MINT[0]))
    paste_rgba(scr, np.array(nimg), int((ex - nw - 6) if rgt else ex - 6) + (-6 if rgt else 0), 144)
    ui_text(scr, ex, 262, C["ui_free_seats"], 18, MUTED_T, right=rgt)
    bx, bw = 38, sw_ - 76
    mp.blend_rr(scr, bx, 296, bw, 8, 4, UI_LINE)
    fw = int(bw * (n - free) / n)
    if fw >= 8:
        mp.blend_rr(scr, (bx + bw - fw) if rtl else bx, 296, fw, 8, 4, INDIGO)
    mp.blend_rr(scr, 16, 334, sw_ - 32, 252, 24, UI_CARD)
    seat_map(scr, state, 30, 350, sw_ - 60, 220, line=1)
    free_ids = [s["id"] for s, o in zip(SEATS, state) if not o][:3]
    for i, lab in enumerate(free_ids):
        cx_ = (sw_ - 16 - 92 - i * 100) if rtl else (16 + i * 100)
        mp.blend_rr(scr, cx_, 604, 92, 36, 12, MINT, 0.16)
        centered_text(scr, cx_ + 46, 611, lab, 17, MINT, bold=True)
    mp.blend_rr_img(bez, scr, 8, 8, sw_, sh_, 40)
    return bez


def draw_ui_scene(fr, t, state, C, rtl):
    """Browser window + phone floating over the background, with a caption."""
    t0 = T_UI0
    exit_p = e_io(prog(t, T_UI1 - 0.7, T_UI1))
    base_a = 1 - exit_p
    sgn = -1 if rtl else 1
    mirror = lambda x: W - x if rtl else x
    # caption
    cx = mirror(120)
    pa = prog(t, t0 + 0.25, t0 + 0.85)
    blit_text(fr, cx, 96, C["ui_label"], 22, SKY, base_a * e_out(pa), bold=True, right=rtl, dy=20 * (1 - e_out(pa)))
    pb = prog(t, t0 + 0.45, t0 + 1.1)
    blit_text(fr, cx, 134, C["ui_title"], 64, WHITE, base_a * e_out(pb), bold=True, right=rtl, dy=24 * (1 - e_out(pb)))
    pc = prog(t, t0 + 0.7, t0 + 1.3)
    blit_text(fr, cx, 216, C["ui_sub1"], 28, MUTED_T, base_a * e_out(pc), right=rtl, dy=18 * (1 - e_out(pc)))
    # feature pills along the bottom
    pills = C["ui_chips"][:3]
    widths = [int(mp.text_width(_DUMMY, lab, 22, True)) + 70 for lab in pills]
    gap = 18
    x_cur = cx
    for i, (lab, wpill) in enumerate(zip(pills, widths)):
        pp = prog(t, t0 + 1.3 + 0.28 * i, t0 + 1.85 + 0.28 * i)
        a_p = base_a * e_out(pp)
        x_l = (x_cur - wpill) if rtl else x_cur
        y_p = 944 + int(18 * (1 - e_out(pp)))
        if a_p > 0:
            mp.blend_rr(fr, x_l, y_p, wpill, 52, 26, (255, 255, 255), 0.09 * a_p)
            cv2.circle(fr, (x_l + (wpill - 26 if rtl else 26), y_p + 26), 6, MINT, -1, cv2.LINE_AA)
            tx_ = x_l + wpill - 46 if rtl else x_l + 46
            blit_text(fr, tx_, y_p + 9, lab, 22, WHITE, a_p, bold=True, right=rtl)
        x_cur = x_l - gap if rtl else x_l + wpill + gap
    bob = 7 * math.sin(t * 1.4)
    # browser window
    p1 = prog(t, t0, t0 + 1.0)
    win = ui_window(state, C, rtl)
    warp_layer(fr, win, lerp(0.78, 0.86, e_out(p1)) * (1 - 0.12 * exit_p), mirror(800), lerp(760, 590, e_out(p1)) + bob,
               sgn * 0.045, e_out(min(p1 * 1.6, 1)) * base_a, radius=22)
    # phone
    p2 = prog(t, t0 + 0.5, t0 + 1.5)
    ph = ui_phone(state, C, rtl)
    px = mirror(1535)
    warp_layer(fr, ph, lerp(0.78, 0.92, e_back(p2) if p2 > 0 else 0) * (1 - 0.12 * exit_p), lerp(px + sgn * 120, px, e_out(p2)),
               lerp(760, 640, e_out(p2)) - bob * 0.8, -sgn * 0.035, e_out(min(p2 * 1.5, 1)) * base_a, radius=44, glow=0.22)


# ---- website demo: "Live overview" inside the client's own site (concept mock-up) -------------
_CHROME = {}
GOLD_BGR = (85, 140, 175)


def load_site(folder, lang):
    meta = json.load(open(os.path.join(folder, f"meta_{lang}.json")))

    def rd(name):
        im = cv2.imread(os.path.join(folder, name))
        if im is None:
            raise SystemExit(f"missing site asset: {name} (run ariela_capture.py or mazeh9_capture.py first)")
        return im

    f = meta["files"]
    return dict(meta=meta, before=rd("home_before.png"), after=rd(f["home_after"]), hover=rd(f["home_hover"]),
                live=[rd(f["live_0"]), rd(f["live_1"])], black=None)


def chrome_img(url):
    if url in _CHROME:
        return _CHROME[url]
    img = Image.new("RGB", (3840, 112), (44, 42, 40))
    d = ImageDraw.Draw(img)
    for i, col in enumerate(((255, 95, 87), (254, 188, 46), (40, 200, 64))):
        d.ellipse((44 + i * 52, 42, 72 + i * 52, 70), fill=col)
    d.rounded_rectangle((820, 22, 3020, 90), radius=34, fill=(70, 68, 66))
    d.text((1920, 57), url, font=mp.font(36), fill=(236, 236, 236), anchor="mm")
    arr = np.array(img)[:, :, ::-1].copy()
    _CHROME[url] = arr
    return arr


def blend_img(a, b, al):
    if al <= 0:
        return a
    if al >= 1:
        return b
    return cv2.addWeighted(a, 1 - al, b, al, 0)


def site_cam(L, meta):
    s0, cx0, cy0 = 0.3906, 960.0, 590.0
    n = meta["nav_item"]
    nx, ny = 2 * (n["x"] + n["w"] / 2), 112 + 2 * (n["y"] + n["h"] / 2)
    sz = meta.get("nav_zoom", 0.80)
    czx, czy = 1150 - sz * (nx - 1920), 540 - sz * (ny - 1136)
    s3 = 0.46
    keys = [(0.8, (s0, cx0, cy0), False), (2.6, (s0 * 1.03, cx0, cy0), False), (3.7, (sz, czx, czy), True),
            (5.4, (sz * 1.04, czx, czy), False), (6.7, (s0, cx0, cy0), True), (8.3, (s3, 960.0, 150 + s3 * 1136), True),
            (T_SITE_LEN - 0.7, (s3 * 1.06, 960.0, 150 + s3 * 1136 - 70), False)]  # slow drift while the page stays live
    if L < 0.8:
        p = e_out(L / 0.8)
        return lerp(0.34, s0, p), cx0, lerp(650, cy0, p), e_out(min(L / 0.55, 1))
    prev_t, prev_v = keys[0][0], keys[0][1]
    for t1, v1, io in keys[1:]:
        if L <= t1:
            p = (L - prev_t) / (t1 - prev_t)
            p = e_io(p) if io else p
            return (lerp(prev_v[0], v1[0], p), lerp(prev_v[1], v1[1], p), lerp(prev_v[2], v1[2], p), 1.0)
        prev_t, prev_v = t1, v1
    return prev_v[0], prev_v[1], prev_v[2], 1.0


def site_page(L, A):
    """Return the page screenshot to show at local time L (crossfades between the real captures)."""
    pg = A["before"]
    pg = blend_img(pg, A["after"], prog(L, 2.7, 3.1))
    pg = blend_img(pg, A["hover"], prog(L, 5.0, 5.12))
    pg = blend_img(pg, A["live"][0], prog(L, 5.5, 6.0))
    pg = blend_img(pg, A["live"][1], prog(L, 6.8, 7.15))
    if L < 1.8:  # page is still loading: fade up from black
        pg = (pg * e_out(prog(L, 1.4, 1.8))).astype(np.uint8)
    return pg


def draw_priv_icon(fr, kind, cx, cy, color, a):
    """Simple line icons (computer, camera with a slash, globe) drawn with OpenCV."""
    ov = fr.copy()
    AA = cv2.LINE_AA
    if kind == "computer":
        cv2.rectangle(ov, (cx - 54, cy - 40), (cx + 54, cy + 26), color, 5, AA)
        cv2.line(ov, (cx, cy + 26), (cx, cy + 46), color, 5, AA)
        cv2.line(ov, (cx - 26, cy + 48), (cx + 26, cy + 48), color, 5, AA)
        cv2.rectangle(ov, (cx - 14, cy - 12), (cx + 14, cy + 10), color, -1, AA)  # lock
        cv2.ellipse(ov, (cx, cy - 12), (9, 12), 0, 180, 360, color, 4, AA)
    elif kind == "camera":
        cv2.rectangle(ov, (cx - 50, cy - 26), (cx + 50, cy + 32), color, 5, AA)
        cv2.rectangle(ov, (cx - 20, cy - 40), (cx + 8, cy - 26), color, 5, AA)
        cv2.circle(ov, (cx, cy + 3), 16, color, 5, AA)
        cv2.line(ov, (cx - 60, cy - 44), (cx + 60, cy + 50), UI_CARD, 14, AA)  # gap around the slash
        cv2.line(ov, (cx - 60, cy - 44), (cx + 60, cy + 50), color, 6, AA)
    else:  # globe
        r = 48
        cv2.circle(ov, (cx, cy), r, color, 5, AA)
        cv2.ellipse(ov, (cx, cy), (20, r), 0, 0, 360, color, 4, AA)
        cv2.line(ov, (cx - r, cy), (cx + r, cy), color, 4, AA)
        for dy in (-24, 24):
            half = int(math.sqrt(r * r - dy * dy))
            cv2.line(ov, (cx - half, cy + dy), (cx + half, cy + dy), color, 4, AA)
    fr[:] = (fr * (1 - a) + ov * a).astype(np.uint8)


def draw_priv_scene(fr, t, C, rtl):
    """Plain-words reassurance slide: stays on site, no pictures kept, used worldwide."""
    L = t - T_PRIV0
    a_scene = e_out(prog(L, 0.0, 0.6)) * (1 - e_io(prog(L, T_PRIV_LEN - 0.5, T_PRIV_LEN)))
    if a_scene <= 0:
        return
    tmp = fr.copy()
    cxm = W // 2

    def rise(t0, dur=0.55):
        p = prog(L, t0, t0 + dur)
        return e_out(p), 24 * (1 - e_out(p))

    a, dy = rise(0.2)
    centered_text(tmp, cxm, 96 + dy, C["priv_label"], 24, SKY, a, bold=True)
    a, dy = rise(0.4)
    centered_text(tmp, cxm, 140 + dy, C["priv_title"], 78, WHITE, a, bold=True)
    a, dy = rise(0.7)
    centered_text(tmp, cxm, 252 + dy, C["priv_sub"], 34, MUTED_T, a)
    cw, ch, gap = 520, 400, 40
    left = (W - (3 * cw + 2 * gap)) // 2
    top = 360
    kinds, cols = ["computer", "camera", "globe"], [MINT, SKY, INDIGO]
    for i, (title, lines) in enumerate(C["priv_cards"]):
        slot = (2 - i) if rtl else i  # Hebrew reads right to left: first card on the right
        x = left + slot * (cw + gap)
        a, dy = rise(1.0 + 0.7 * i, 0.6)
        if a <= 0:
            continue
        y = int(top + dy)
        mp.blend_rr(tmp, x, y, cw, ch, 28, UI_LINE, a)
        mp.blend_rr(tmp, x + 2, y + 2, cw - 4, ch - 4, 26, UI_CARD, a)
        draw_priv_icon(tmp, kinds[i], x + cw // 2, y + 100, cols[i], a)
        centered_text(tmp, x + cw // 2, y + 180, title, 36, WHITE, a, bold=True)
        for j, ln in enumerate(lines):
            centered_text(tmp, x + cw // 2, y + 244 + j * 38, ln, 25, MUTED_T, a)
    a, dy = rise(3.4)
    centered_text(tmp, cxm, 830 + dy, C["priv_close"], 34, WHITE, a, bold=True)
    a, dy = rise(4.0)
    centered_text(tmp, cxm, 960 + dy, C["priv_src"], 20, SLATE if False else MUTED_T, a * 0.8)
    fr[:] = (fr * (1 - a_scene) + tmp * a_scene).astype(np.uint8)


def draw_cursor(fr, x, y, a=1.0, k=1.25):
    pts = (np.array([[0, 0], [0, 26], [6.5, 20.5], [11, 31], [15, 29], [10.5, 19], [19, 19]], np.float32) * k
           + np.array([x, y], np.float32)).astype(np.int32)
    ov = fr.copy()
    cv2.fillPoly(ov, [pts], (255, 255, 255), cv2.LINE_AA)
    cv2.polylines(ov, [pts], True, (20, 20, 20), 2, cv2.LINE_AA)
    fr[:] = (fr * (1 - a) + ov * a).astype(np.uint8)


def site_caption(fr, L, C, rtl, a_scene, band_a=0.62):
    # soft dark band so captions stay readable over the page
    band = np.linspace(band_a, 0.0, 190, dtype=np.float32)[:, None, None]
    fr[:190] = (fr[:190] * (1 - band * a_scene)).astype(np.uint8)
    phases = [(1.5, 3.3, C["site_p1"]), (3.3, 5.9, C["site_p2"]), (6.5, 8.9, C["site_p3"])]
    x = W - 120 if rtl else 120
    for t0, t1, (label, title) in phases:
        a = e_out(prog(L, t0, t0 + 0.45)) * (1 - e_out(prog(L, t1 - 0.3, t1))) if t1 < 8.9 else e_out(prog(L, t0, t0 + 0.45))
        a *= a_scene
        if a > 0.01:
            blit_text(fr, x, 38, label, 20, SKY, a, bold=True, right=rtl)
            blit_text(fr, x, 66, title, 46, WHITE, a, bold=True, right=rtl, dy=10 * (1 - a))


def draw_site_scene(fr, t, C, rtl):
    A = SITE
    meta = A["meta"]
    L = t - T_SITE0
    exit_p = e_io(prog(L, T_SITE_LEN - 0.7, T_SITE_LEN))
    a_scene = 1 - exit_p
    s, cx, cy, a_in = site_cam(L, meta)
    s *= 1 - 0.08 * exit_p
    # address bar: typing, then the new path after the click
    full = meta.get("url", "ariela.today")
    live_url = meta.get("url_live", full + "/live-overview")
    accent = tuple(meta.get("accent_bgr", GOLD_BGR))
    if L < 0.5:
        url = ""
    elif L < 1.5:
        url = full[:max(1, int(len(full) * (L - 0.5) / 1.0))]
    else:
        url = full
    if L >= 5.6:
        url = live_url if L >= 5.7 else full
    win = np.vstack([chrome_img(url), site_page(L, A)])
    warp_layer(fr, win, s, cx, cy, 0.0, a_in * a_scene, radius=70, glow=0.25)

    def to_frame(px, py):  # window-image px -> frame px
        return cx + s * (px - 1920), cy + s * (py - 1136)

    def css_to_frame(x, y):
        return to_frame(2 * x, 112 + 2 * y)

    n = meta["nav_item"]
    # highlight ring around the new menu item
    ring_a = prog(L, 3.3, 3.6) * (1 - prog(L, 5.0, 5.2)) * a_scene
    if ring_a > 0:
        x0, y0 = css_to_frame(n["x"], n["y"])
        x1, y1 = css_to_frame(n["x"] + n["w"], n["y"] + n["h"])
        pad = int(10 + 8 * math.sin(L * 7))
        ov = fr.copy()
        cv2.rectangle(ov, (int(x0) - pad, int(y0) - pad), (int(x1) + pad, int(y1) + pad), accent, 3, cv2.LINE_AA)
        fr[:] = (fr * (1 - ring_a) + ov * ring_a).astype(np.uint8)
    # cursor: glides to the new item, clicks
    if 4.1 <= L < 6.5:
        tx, ty = css_to_frame(n["x"] + n["w"] * 0.5, n["y"] + n["h"] * 0.55)
        sx, sy = css_to_frame(1250, 780)
        p = e_out(prog(L, 4.1, 5.0))
        px_, py_ = lerp(sx, tx, p), lerp(sy, ty, p)
        ca = e_out(prog(L, 4.1, 4.4)) * (1 - e_out(prog(L, 6.0, 6.5))) * a_scene
        pr = prog(L, 5.3, 5.85)
        if 0 < pr < 1:  # click ripple
            ov = fr.copy()
            cv2.circle(ov, (int(tx), int(ty)), int(lerp(8, 64, e_out(pr))), (255, 255, 255), 3, cv2.LINE_AA)
            k = (1 - pr) * 0.8 * a_scene
            fr[:] = (fr * (1 - k) + ov * k).astype(np.uint8)
        draw_cursor(fr, px_, py_, ca)
    # pulse around the counter when a seat is taken
    big = meta.get("big")
    if big:
        pr = prog(L, 6.85, 7.7)
        if 0 < pr < 1:
            x0, y0 = css_to_frame(big["x"], big["y"])
            x1, y1 = css_to_frame(big["x"] + big["w"], big["y"] + big["h"])
            pad = int(lerp(6, 34, e_out(pr)))
            ov = fr.copy()
            cv2.rectangle(ov, (int(x0) - pad, int(y0) - pad), (int(x1) + pad, int(y1) + pad), accent, 3, cv2.LINE_AA)
            k = (1 - pr) * 0.9 * a_scene
            fr[:] = (fr * (1 - k) + ov * k).astype(np.uint8)
    site_caption(fr, L, C, rtl, a_scene, meta.get("caption_band", 0.62))
    # optional 'concept preview' tag (enable with --concept-tag)
    pa = (e_out(prog(L, 0.9, 1.4)) * a_scene) if SHOW_CONCEPT else 0.0
    tw = int(mp.text_width(_DUMMY, C["site_concept"], 21, True)) + 44
    px = W - 40 - tw if rtl else 40
    if pa > 0:
        mp.blend_rr(fr, px, H - 74, tw, 42, 21, (28, 18, 12), 0.88 * pa)
        mp.blend_rr(fr, px, H - 74, tw, 42, 21, (255, 255, 255), 0.10 * pa)
        blit_text(fr, px + (tw - 22 if rtl else 22), H - 66, C["site_concept"], 21, WHITE, pa, bold=True, right=rtl)



# ---- scene timeline --------------------------------------------------------------------
def dash_params(t, rtl):
    cxf = 1280 if rtl else 640
    s_enter = lerp(1.30, 0.98, e_out(prog(t, T_DASH_IN, 4.1)))
    a = e_out(prog(t, T_DASH_IN, 3.7))
    s_hold = s_enter + 0.04 * prog(t, 4.1, T_ZOOM0)
    p2 = e_io(prog(t, T_ZOOM0, T_ZOOM1))
    s = lerp(s_hold, 0.60, p2)
    cx = lerp(960, cxf, p2)
    cy = lerp(540, 548, p2)
    tilt = (-0.05 if rtl else 0.05) * p2
    p3 = e_io(prog(t, T_DASH_FADE, T_DASH_FADE + 1.0))
    s *= 1 - 0.22 * p3
    a *= 1 - p3
    return s, cx, cy, tilt, a


def scene(t, dash_frames, states, src_fps, rtl, lang):
    C = COPY[lang]
    fr = background(t)
    idx = int(clamp((t - T_DASH_IN) * src_fps, 0, len(dash_frames) - 1))
    if T_DASH_IN <= t < T_DASH_FADE + 1.1:
        y0, y1, x0, x1 = CROP
        dash = cv2.imdecode(np.frombuffer(dash_frames[idx], np.uint8), 1)[y0:y1, x0:x1]
        s, cx, cy, tilt, a = dash_params(t, rtl)
        warp_layer(fr, dash, s, cx, cy, tilt, a)
    if 7.3 <= t < T_COPY_FADE + 0.7:
        a_all = 1 - e_io(prog(t, T_COPY_FADE, T_COPY_FADE + 0.6))
        if a_all > 0:
            tmp = fr.copy()
            draw_copy(tmp, t, rtl, C)
            fr[:] = (fr * (1 - a_all) + tmp * a_all).astype(np.uint8) if a_all < 1 else tmp
    if T_UI0 <= t < T_UI1:
        ui_idx = int(clamp((t - T_UI0 + T_UI_SRC - T_DASH_IN) * src_fps, 0, len(dash_frames) - 1))
        draw_ui_scene(fr, t, states[ui_idx], C, rtl)
    if SITE is not None and T_SITE0 <= t < T_SITE0 + T_SITE_LEN + 0.05:
        draw_site_scene(fr, t, C, rtl)
    if PRIVACY and T_PRIV0 <= t < T_PRIV0 + T_PRIV_LEN + 0.05:
        draw_priv_scene(fr, t, C, rtl)
    if t >= T_LOGO - 0.1:
        q = e_out(prog(t, T_LOGO, T_LOGO + 1.0))
        draw_logo(fr, (t - T_LOGO) * 1.7, a=q)
    return fr


def compose(t, dash_frames, states, src_fps, rtl, lang):
    if t < 3.6:
        intro = background(t)
        draw_logo(intro, t, 1.0)
        if t < 3.0:
            fr = intro
        else:
            p = prog(t, 3.0, 3.6)
            z = 1 + 0.5 * e_in(p)
            M = cv2.getRotationMatrix2D((W / 2, H / 2), 0, z)
            intro_z = cv2.warpAffine(intro, M, (W, H), flags=cv2.INTER_LINEAR)
            nxt = scene(t, dash_frames, states, src_fps, rtl, lang)
            q = e_io(p)
            fr = (intro_z * (1 - q) + nxt * q).astype(np.uint8)
    else:
        fr = scene(t, dash_frames, states, src_fps, rtl, lang)
    fade = 1 - e_io(prog(t, DURATION - 0.8, DURATION))
    if fade < 1:
        fr = (fr * fade).astype(np.uint8)
    return fr


# ---- main -------------------------------------------------------------------------------
def build_dash_frames(args):
    if args.cache and os.path.exists(args.cache):
        with open(args.cache, "rb") as f:
            return pickle.load(f)
    frames, states = [], []

    def sink(i, f, state):
        frames.append(cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 93])[1].tobytes())
        states.append(state)

    ns = argparse.Namespace(source=args.source, seats=args.seats, out=None, title=args.brand, model=args.model,
                            imgsz=args.imgsz, conf=args.conf, min_overlap=0.15, debounce=3, release_seconds=5.0,
                            every=3, loops=2, theme="studio", lang=args.lang, no_blur=args.no_blur,
                            device=getattr(args, "device", "auto"), pose_model=getattr(args, "pose_model", None),
                            pose_imgsz=getattr(args, "pose_imgsz", 1280), pose_every=getattr(args, "pose_every", 3))
    fps = mp.render(ns, sink=sink)
    out = (frames, states, fps)
    if args.cache:
        with open(args.cache, "wb") as f:
            pickle.dump(out, f)
    return out


def main():
    global LOGO, BRAND, TAGLINE, SEATS, SITE, T_LOGO, DURATION, SHOW_CONCEPT, PRIVACY, T_PRIV0, T_SITE0, T_UI0, T_UI1
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--seats", required=True)
    ap.add_argument("--out", default="commercial.mp4")
    ap.add_argument("--brand", default="Study Sight")
    ap.add_argument("--logo", help="optional logo image (PNG with transparency) instead of the built-in mark")
    ap.add_argument("--lang", choices=["en", "he"], default="en")
    ap.add_argument("--model", default="models/yolo26m.pt")
    ap.add_argument("--imgsz", type=int, default=960)
    ap.add_argument("--device", default="auto", help="auto (CUDA, else Apple GPU, else CPU), cpu, mps, cuda")
    ap.add_argument("--pose-model", help="pose model, e.g. models/yolo26m-pose.pt: people it sees standing are not counted")
    ap.add_argument("--pose-imgsz", type=int, default=1280)
    ap.add_argument("--pose-every", type=int, default=3, help="run the pose model every Nth processed frame")
    ap.add_argument("--conf", type=float, default=0.35)
    ap.add_argument("--no-blur", action="store_true", help="do NOT pixelate heads (only for footage you may show)")
    ap.add_argument("--copy", help="JSON file with the video text (see business/commercial_text.json); overrides the built-in text")
    ap.add_argument("--concept-tag", action="store_true", help="show a small 'Concept preview, not the live site' tag on the website scene")
    ap.add_argument("--no-privacy", action="store_true", help="leave out the 'privacy and security' slide")
    ap.add_argument("--site-assets", help="folder from ariela_capture.py: adds the 'Live overview inside the client site' scene")
    ap.add_argument("--cache", help="reuse/store rendered dashboard frames here (speeds up iteration)")
    ap.add_argument("--stills", help="comma-separated times (s): write PNG stills next to --out and exit")
    args = ap.parse_args()

    if args.copy:
        with open(args.copy, encoding="utf-8") as f:
            user = json.load(f)
        COPY[args.lang].update(user.get(args.lang, user))
        COPY[args.lang]["rows"] = [tuple(r) for r in COPY[args.lang]["rows"]][:4]
    SHOW_CONCEPT = args.concept_tag
    BRAND = args.brand
    TAGLINE = COPY[args.lang]["tagline"]
    with open(args.seats) as f:
        SEATS = json.load(f)["seats"]
    if args.logo:
        LOGO = cv2.imread(args.logo, cv2.IMREAD_UNCHANGED)
        if LOGO is None:
            raise SystemExit(f"cannot read logo {args.logo}")
        if LOGO.shape[2] == 3:
            LOGO = np.dstack([LOGO, np.full(LOGO.shape[:2], 255, np.uint8)])

    PRIVACY = not args.no_privacy
    # order: intro, camera + features, [client website], [privacy], product dashboards, end card
    nxt = T_UI0  # first free moment after the camera scene
    if args.site_assets:
        SITE = load_site(args.site_assets, args.lang)
        T_SITE0 = nxt + 0.1
        nxt = T_SITE0 + T_SITE_LEN
    if PRIVACY:
        T_PRIV0 = nxt - 0.1
        nxt = T_PRIV0 + T_PRIV_LEN
    ui_len = T_UI1 - T_UI0
    T_UI0 = nxt - 0.1
    T_UI1 = T_UI0 + ui_len
    T_LOGO = T_UI1 + 0.1
    DURATION = T_LOGO + 4.2
    dash_frames, states, src_fps = build_dash_frames(args)
    rtl = args.lang == "he"
    mp.LANG = args.lang
    mp.apply_theme("apple")  # only for its SF / SF Hebrew fonts; all colours here are local

    if args.stills:
        base = os.path.splitext(args.out)[0]
        for ts in args.stills.split(","):
            t = float(ts)
            cv2.imwrite(f"{base}_t{t:05.2f}.png", compose(t, dash_frames, states, src_fps, rtl, args.lang))
        print("stills written")
        return

    tmp = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False).name
    writer = cv2.VideoWriter(tmp, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    n = int(DURATION * FPS)
    for i in range(n):
        writer.write(compose(i / FPS, dash_frames, states, src_fps, rtl, args.lang))
    writer.release()
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-i", tmp, "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-crf", "16", "-movflags", "+faststart", args.out], check=True)
    os.remove(tmp)
    print(f"wrote {args.out}  ({n} frames, {DURATION:.1f}s)")


if __name__ == "__main__":
    main()
