"""Template B for the commercial: LIGHT, kinetic-typography style (the original `commercial.py` is the dark one).

Hook question, word-by-word -> "See. Know. Go." beside the live footage -> four feature cards ->
live free-seat counter + seat map -> (optional) website demo -> end card. Scenes are joined by colour wipes.
Reuses the detection frames, the website-demo assets and all helpers of commercial.py.

  python -m business.commercial_kinetic --source video.mp4 --seats configs/seats/classroom.json \
      --lang he --copy business/commercial_text_mazeh9.json --site-assets business/assets/mazeh9 --concept-tag \
      --cache runtime/dash.pkl --out kinetic.mp4          # add --stills 1,6,12 for quick PNG previews

Heads are pixelated by default; use --no-blur only for footage you may show.
"""
import argparse
import json
import math
import os
import subprocess
import tempfile

import cv2
import imageio_ffmpeg
import numpy as np

from business import commercial as cm
from business import pitch_video as mp
from business.commercial import _DUMMY, blit_text, centered_text, e_back, e_io, e_out, lerp, prog

W, H, FPS = cm.W, cm.H, cm.FPS

# palette (BGR): cream paper, ink, one electric accent
CREAM, INK, BLUE = (230, 239, 244), (26, 26, 26), (255, 91, 47)
GREEN, GREY, MUTED, WHITE = (106, 166, 18), (192, 202, 207), (112, 112, 112), (255, 255, 255)

# scene boundaries (s): hook | reveal | cards | counter | [site] | end
B_REVEAL, B_CARDS, B_COUNT, B_NEXT = 3.6, 10.4, 16.2, 20.8
WIPE = 0.35  # half-length of a colour wipe

KC = {
    "en": dict(hook=[["Is", "there"], ["a", "free", "seat?"]], hi=("free",),
               words=["See.", "Know.", "Go."],
               subs=["Every seat, live on camera.", "Free or taken, in real time.", "Walk in. Sit down."],
               cards="Built for real spaces."),
    "he": dict(hook=[["יש", "מושב"], ["פנוי", "עכשיו?"]], hi=("פנוי",),
               words=["רואים.", "יודעים.", "מגיעים."],
               subs=["כל מושב, חי במצלמה.", "פנוי או תפוס, בזמן אמת.", "נכנסים. יושבים."],
               cards="בנוי למרחבים אמיתיים."),
}

_dash_cache = {}


# ---- helpers -------------------------------------------------------------------------------
def clip_rect(x, y, w, h):
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
    return x0, y0, x1 - x0, y1 - y0


def rrect(fr, x, y, w, h, r, color, a=1.0):
    """Rounded rectangle that tolerates being partly off-screen."""
    if a <= 0 or w < 4 or h < 4:
        return
    m = mp.rr_mask(int(w), int(h), int(min(r, w // 2, h // 2)))
    x, y = int(x), int(y)
    x0, y0, cw, ch = clip_rect(x, y, int(w), int(h))
    if cw <= 0 or ch <= 0:
        return
    sub = m[y0 - y:y0 - y + ch, x0 - x:x0 - x + cw, None] * a
    roi = fr[y0:y0 + ch, x0:x0 + cw]
    roi[:] = (roi * (1 - sub) + np.array(color, np.float32) * sub).astype(np.uint8)


def shadow(fr, x, y, w, h, r=28, dy=18, blur=30, strength=0.16, a=1.0):
    if a <= 0:
        return
    layer = np.zeros((H, W), np.float32)
    x0, y0, cw, ch = clip_rect(int(x), int(y + dy), int(w), int(h))
    if cw <= 0 or ch <= 0:
        return
    m = mp.rr_mask(int(w), int(h), int(r))
    ox, oy = x0 - int(x), y0 - int(y + dy)
    layer[y0:y0 + ch, x0:x0 + cw] = m[oy:oy + ch, ox:ox + cw]
    layer = cv2.GaussianBlur(layer, (0, 0), blur) * strength * a
    fr[:] = (fr * (1 - layer[..., None]) + 0.5).astype(np.uint8)  # +0.5: round, don't floor (floor leaves a faint ghost box)


def mx(x, w, rtl):
    """Mirror a left edge for right-to-left layouts."""
    return W - x - w if rtl else x


def new_frame():
    return np.full((H, W, 3), CREAM, np.uint8)


def brand_tag(fr, rtl, a=1.0):
    blit_text(fr, W - 100 if rtl else 100, 56, cm.BRAND, 26, MUTED, a, bold=True, right=rtl)


def wipe(fr, t, tb, rtl):
    """Blue panel sweeps across (covering fully at tb), then clears the other way."""
    p = (t - (tb - WIPE)) / (2 * WIPE)
    if not 0 < p < 1:
        return
    if p < 0.5:
        q = e_io(p * 2)
        x0, x1 = W * (1 - q), W
    else:
        q = e_io((p - 0.5) * 2)
        x0, x1 = 0, W * (1 - q)
    if rtl:
        x0, x1 = W - x1, W - x0
    fr[:, int(x0):int(x1)] = BLUE


# ---- scenes ------------------------------------------------------------------------------
def scene_hook(fr, t, C, rtl):
    K = KC[cm.LANG_KEY]
    size = 170
    n_words = 0
    brand_tag(fr, rtl, prog(t, 0.2, 0.7))
    for li, words in enumerate(K["hook"]):
        cy = H / 2 + (li - 0.5) * size * 1.2
        widths = [mp.text_width(_DUMMY, w, size, True) for w in words]
        gap = size * 0.3
        total = sum(widths) + gap * (len(words) - 1)
        edge = (W / 2 + total / 2) if rtl else (W / 2 - total / 2)
        for wd, wid in zip(words, widths):
            ta = 0.35 + 0.22 * n_words
            n_words += 1
            xc = edge - wid / 2 if rtl else edge + wid / 2
            edge += -(wid + gap) if rtl else (wid + gap)
            p = prog(t, ta, ta + 0.5)
            if p <= 0:
                continue
            s = max(e_back(p), 0.02)
            sz = max(int(size * s), 6)
            col = BLUE if wd in K["hi"] else INK
            centered_text(fr, xc, cy - sz * 0.78 + 30 * (1 - e_out(p)), wd, sz, col, min(p * 3, 1), bold=True)
    # accent underline under the highlighted word once everything has landed
    u = e_out(prog(t, 1.9, 2.5))
    if u > 0:
        bw = int(420 * u)
        rrect(fr, W / 2 - bw / 2, H / 2 + size * 1.1, bw, 10, 5, BLUE)


def dash_img(dash_frames, idx):
    if idx not in _dash_cache:
        y0, y1, x0, x1 = cm.CROP
        if len(_dash_cache) > 8:
            _dash_cache.clear()
        _dash_cache[idx] = cv2.imdecode(np.frombuffer(dash_frames[idx], np.uint8), 1)[y0:y1, x0:x1]
    return _dash_cache[idx]


def scene_reveal(fr, t, C, rtl, dash_frames, src_fps):
    K = KC[cm.LANG_KEY]
    tl = t - B_REVEAL
    brand_tag(fr, rtl)
    # footage card
    idx = int(min(max(tl * src_fps, 0), len(dash_frames) - 1))
    dash = dash_img(dash_frames, idx)
    p = e_out(prog(tl, 0.1, 1.1))
    s = lerp(0.40, 0.50, p) + 0.012 * tl / 6.8
    sw, sh = dash.shape[1] * s, dash.shape[0] * s
    cx = (590 if rtl else 1330) + (1 - p) * (-140 if rtl else 140)
    cy = 540
    shadow(fr, cx - sw / 2, cy - sh / 2, sw, sh, 30, dy=24, blur=40, strength=0.26, a=p)
    cm.warp_layer(fr, dash, s, cx, cy, 0.0, p, radius=34, glow=0)
    # words
    edge = W - 120 if rtl else 120
    starts = [0.5, 2.2, 3.9]
    for i, (word, sub) in enumerate(zip(K["words"], K["subs"])):
        pa = prog(tl, starts[i], starts[i] + 0.55)
        if pa <= 0:
            continue
        active = tl < starts[i + 1] if i < 2 else True
        col = INK if active else (150, 150, 150)
        y = 150 + i * 255
        off = (1 - e_out(pa)) * (80 if rtl else -80)
        blit_text(fr, edge + off, y, word, 170, col, e_out(pa), bold=True, right=rtl)
        if active:
            ps = prog(tl, starts[i] + 0.35, starts[i] + 0.9)
            blit_text(fr, edge, y + 196, sub, 32, BLUE, e_out(ps), bold=True, right=rtl, dy=12 * (1 - e_out(ps)))


def scene_cards(fr, t, C, rtl):
    K = KC[cm.LANG_KEY]
    tl = t - B_CARDS
    brand_tag(fr, rtl)
    ph = prog(tl, 0.0, 0.5)
    blit_text(fr, W - 120 if rtl else 120, 96, K["cards"], 76, INK, e_out(ph), bold=True, right=rtl, dy=20 * (1 - e_out(ph)))
    cw, ch, gap = 820, 250, 40
    accents = [BLUE, GREEN, INK, BLUE]
    for i, (title, sub) in enumerate(C["rows"]):
        col, row = i % 2, i // 2
        x = mx(120 + col * (cw + gap), cw, rtl)
        y = 270 + row * (ch + gap)
        p = prog(tl, 0.35 + 0.28 * i, 0.35 + 0.28 * i + 0.6)
        if p <= 0:
            continue
        s = e_out(p)
        dy = int(40 * (1 - s))
        shadow(fr, x, y + dy, cw, ch, 28, dy=14, blur=24, strength=0.13, a=s)
        rrect(fr, x, y + dy, cw, ch, 28, WHITE, s)
        # number chip
        cx_ = x + cw - 64 if rtl else x + 64
        cv2.circle(fr, (int(cx_), int(y + dy + 66)), int(30 * s), accents[i], -1, cv2.LINE_AA)
        blit_text(fr, cx_ - 17, y + dy + 66 - 21, f"0{i + 1}", 26, WHITE, s, bold=True)
        tx = x + cw - 124 if rtl else x + 124
        blit_text(fr, tx, y + dy + 38, title, 40, INK, s, bold=True, right=rtl)
        blit_text(fr, tx, y + dy + 112, sub, 26, MUTED, s, right=rtl)


def draw_map(fr, state, x, y, w, h):
    allp = np.array([p for s in cm.SEATS for p in s["polygon"]], float)
    mn, mxp = allp.min(axis=0), allp.max(axis=0)
    sc = min(w / (mxp[0] - mn[0]), h / (mxp[1] - mn[1]))
    ox = x + (w - (mxp[0] - mn[0]) * sc) / 2
    oy = y + (h - (mxp[1] - mn[1]) * sc) / 2
    for s, occ in zip(cm.SEATS, state):
        pts = ((np.array(s["polygon"], float) - mn) * sc + [ox, oy]).astype(np.int32)
        cv2.fillPoly(fr, [pts], GREY if occ else GREEN, cv2.LINE_AA)
        cv2.polylines(fr, [pts], True, WHITE, 3, cv2.LINE_AA)


def scene_count(fr, t, C, rtl, states, src_fps):
    tl = t - B_COUNT
    brand_tag(fr, rtl)
    idx = int(min(max((t - B_REVEAL) * src_fps, 0), len(states) - 1))
    state = states[idx]
    free, total = state.count(False), len(state)
    p = prog(tl, 0.2, 1.4)
    shown = int(round(free * e_out(p)))
    edge = W - 130 if rtl else 130
    blit_text(fr, edge, 150, C["ui_free_now"], 36, BLUE, e_out(prog(tl, 0, 0.5)), bold=True, right=rtl)
    blit_text(fr, edge, 205, str(shown), 400, INK, 1.0, bold=True, right=rtl)
    pa = prog(tl, 0.9, 1.5)
    blit_text(fr, edge, 650, C["ui_of"].format(n=total), 48, MUTED, e_out(pa), right=rtl, dy=14 * (1 - e_out(pa)))
    # live pill
    pl = prog(tl, 1.3, 1.9)
    pw = int(mp.text_width(_DUMMY, C["ui_live"], 30, True)) + 70
    px = int(mx(130, pw, rtl))
    rrect(fr, px, 780, pw, 62, 31, INK, e_out(pl))
    if pl > 0:
        cv2.circle(fr, (px + (pw - 30 if rtl else 30), 811), 8, (100, 100, 255) if int(t * 2) % 2 else BLUE, -1, cv2.LINE_AA)
        blit_text(fr, px + (pw - 52 if rtl else 52), 797, C["ui_live"], 30, WHITE, e_out(pl), bold=True, right=rtl)
    # seat map card
    cw, ch = 860, 760
    x = int(mx(1000, cw, rtl))
    pm = e_out(prog(tl, 0.2, 1.0))
    shadow(fr, x, 160 + (1 - pm) * 50, cw, ch, 34, dy=22, blur=34, strength=0.16, a=pm)
    rrect(fr, x, 160 + (1 - pm) * 50, cw, ch, 34, WHITE, pm)
    if pm > 0.98:
        draw_map(fr, state, x + 40, 160 + 60, cw - 80, ch - 120)
    else:
        tmp = fr.copy()
        draw_map(tmp, state, x + 40, 160 + 60 + int((1 - pm) * 50), cw - 80, ch - 120)
        fr[:] = (fr * (1 - pm) + tmp * pm).astype(np.uint8)


def site_caption_light(fr, L, C, rtl, a_scene):
    phases = [(1.5, 3.3, C["site_p1"]), (3.3, 5.9, C["site_p2"]), (6.5, 8.9, C["site_p3"])]
    x = W - 120 if rtl else 120
    for t0, t1, (label, title) in phases:
        a = e_out(prog(L, t0, t0 + 0.45)) * (1 - e_out(prog(L, t1 - 0.3, t1))) if t1 < 8.9 else e_out(prog(L, t0, t0 + 0.45))
        a *= a_scene
        if a > 0.01:
            blit_text(fr, x, 38, label, 20, BLUE, a, bold=True, right=rtl)
            blit_text(fr, x, 66, title, 46, INK, a, bold=True, right=rtl, dy=10 * (1 - a))


def scene_end(fr, t, t0, C, rtl):
    tl = t - t0
    cx, cy = W / 2, H / 2 - 40
    mark_w = 3 * 54 + 2 * 14
    wm_w = mp.text_width(_DUMMY, cm.BRAND, 112, True)
    total = mark_w + 48 + wm_w
    left = cx - total / 2
    cm.draw_mark(fr, left + mark_w / 2, cy, tl)
    pw = prog(tl, 0.9, 1.9)
    blit_text(fr, left + mark_w + 48 - 30 * (1 - e_out(pw)), cy - 78, cm.BRAND, 112, INK, e_out(min(pw * 1.6, 1)),
              bold=True, reveal=e_out(pw))
    pt = prog(tl, 1.8, 2.6)
    tw = mp.text_width(_DUMMY, cm.TAGLINE, 40, True)
    blit_text(fr, cx - tw / 2, cy + 130, cm.TAGLINE, 40, BLUE, e_out(pt), bold=True, dy=14 * (1 - e_out(pt)))


# ---- frame -------------------------------------------------------------------------------
def make_frame(t, dash_frames, states, src_fps, rtl, bounds, duration):
    C = cm.COPY[cm.LANG_KEY]
    fr = new_frame()
    i = sum(t >= b for b in bounds)
    has_site = cm.SITE is not None
    names = ["hook", "reveal", "cards", "count"] + (["site"] if has_site else []) + ["end"]
    name = names[i]
    if name == "hook":
        scene_hook(fr, t, C, rtl)
    elif name == "reveal":
        scene_reveal(fr, t, C, rtl, dash_frames, src_fps)
    elif name == "cards":
        scene_cards(fr, t, C, rtl)
    elif name == "count":
        scene_count(fr, t, C, rtl, states, src_fps)
    elif name == "site":
        cm.draw_site_scene(fr, t, C, rtl)
    else:
        scene_end(fr, t, bounds[-1], C, rtl)
    for b in bounds:
        wipe(fr, t, b, rtl)
    fade = 1 - e_io(prog(t, duration - 0.8, duration))
    if fade < 1:
        fr = (fr * fade + np.array(CREAM, np.float32) * (1 - fade)).astype(np.uint8)
    return fr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--seats", required=True)
    ap.add_argument("--out", default="commercial_kinetic.mp4")
    ap.add_argument("--brand", default="Study Sight")
    ap.add_argument("--lang", choices=["en", "he"], default="en")
    ap.add_argument("--model", default="models/yolo26m.pt")
    ap.add_argument("--imgsz", type=int, default=960)
    ap.add_argument("--conf", type=float, default=0.35)
    ap.add_argument("--no-blur", action="store_true", help="do NOT pixelate heads (only for footage you may show)")
    ap.add_argument("--copy", help="JSON with the video text (same file as commercial.py)")
    ap.add_argument("--concept-tag", action="store_true")
    ap.add_argument("--site-assets", help="folder from ariela_capture.py / mazeh9_capture.py")
    ap.add_argument("--cache", help="reuse/store rendered dashboard frames (use a cache with the same blur setting!)")
    ap.add_argument("--stills", help="comma-separated times (s): write PNG stills next to --out and exit")
    args = ap.parse_args()

    if args.copy:
        with open(args.copy, encoding="utf-8") as f:
            user = json.load(f)
        cm.COPY[args.lang].update(user.get(args.lang, user))
        cm.COPY[args.lang]["rows"] = [tuple(r) for r in cm.COPY[args.lang]["rows"]][:4]
    cm.LANG_KEY = args.lang
    cm.SHOW_CONCEPT = args.concept_tag
    cm.BRAND = args.brand
    cm.TAGLINE = cm.COPY[args.lang]["tagline"]
    with open(args.seats) as f:
        cm.SEATS = json.load(f)["seats"]
    bounds = [B_REVEAL, B_CARDS, B_COUNT, B_NEXT]
    if args.site_assets:
        cm.SITE = cm.load_site(args.site_assets, args.lang)
        cm.T_SITE0 = B_NEXT - 0.2  # site scene starts under the wipe
        cm.site_caption = site_caption_light  # ink-on-cream captions instead of white-on-dark
        bounds.append(B_NEXT + cm.T_SITE_LEN)
    duration = bounds[-1] + 4.6
    dash_frames, states, src_fps = cm.build_dash_frames(args)
    rtl = args.lang == "he"
    mp.LANG = args.lang
    mp.apply_theme("apple")  # fonts only

    if args.stills:
        base = os.path.splitext(args.out)[0]
        for ts in args.stills.split(","):
            t = float(ts)
            cv2.imwrite(f"{base}_t{t:05.2f}.png", make_frame(t, dash_frames, states, src_fps, rtl, bounds, duration))
        print("stills written")
        return

    tmp = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False).name
    writer = cv2.VideoWriter(tmp, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    n = int(duration * FPS)
    for i in range(n):
        writer.write(make_frame(i / FPS, dash_frames, states, src_fps, rtl, bounds, duration))
    writer.release()
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-i", tmp, "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-crf", "16", "-movflags", "+faststart", args.out], check=True)
    os.remove(tmp)
    print(f"wrote {args.out}  ({n} frames, {duration:.1f}s)")


if __name__ == "__main__":
    main()
