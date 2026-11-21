"""Render a side-by-side pitch video: camera footage with detections (left) and the
live seat dashboard (right), generated from the same frames so they are always in sync.

  python -m business.pitch_video --source video.mp4 --seats configs/seats/classroom.json --out pitch.mp4
  python -m business.pitch_video ... --theme apple --lang he

Themes: dark (default) and apple (light, soft, friendly). Languages: en, he (right-to-left).
Faces are anonymized by default (heads of detected people are pixelated). Use --no-blur
only for footage you are allowed to show.
"""
import argparse
import json
import os
import subprocess
import tempfile
from functools import lru_cache

import cv2
import imageio_ffmpeg
import numpy as np
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont
from ultralytics import YOLO

from study_sight.core import PERSON
from study_sight.fixed_zones import SeatTracker
from study_sight.core import pick_device
from study_sight.posture import PoseGate, split_seated_standing

W, H = 1920, 1080
VID_X, VID_Y, VID_W = 40, 130, 1100
PANEL_X, PANEL_Y, PANEL_W, PANEL_H = 1180, 130, 700, 910

# ---- themes (BGR) ---------------------------------------------------------------
THEMES = {
    "dark": dict(BG=(25, 20, 15), CARD=(38, 31, 24), BORDER=(62, 52, 44), FREE=(129, 211, 52),
                 BUSY=(96, 91, 248), MUTED=(170, 160, 150), TEXT=(245, 240, 236), ACCENT=(255, 190, 90),
                 TILE=(25, 20, 15), SEATLBL=(245, 240, 236), STATIC=False),
    "studio": dict(BG=(28, 17, 11), CARD=(40, 27, 17), BORDER=(66, 50, 38), FREE=(153, 211, 52),
                   BUSY=(248, 140, 129), MUTED=(184, 163, 148), TEXT=(249, 245, 241), ACCENT=(252, 211, 125),
                   TILE=(28, 17, 11), SEATLBL=(249, 245, 241), STATIC=False),
    "apple": dict(BG=(247, 245, 245), CARD=(255, 255, 255), BORDER=(234, 229, 229), FREE=(89, 199, 52),
                  BUSY=(255, 122, 0), MUTED=(139, 134, 134), TEXT=(31, 29, 29), ACCENT=(255, 255, 255),
                  TILE=(247, 245, 245), SEATLBL=(255, 255, 255), STATIC=True),
}
THEME = "dark"
LANG = "en"
BG = CARD = BORDER = FREE = BUSY = MUTED = TEXT = ACCENT = TILE = SEATLBL = None
STATIC = False


def apply_theme(name):
    global THEME, BG, CARD, BORDER, FREE, BUSY, MUTED, TEXT, ACCENT, TILE, SEATLBL, STATIC
    THEME = name
    t = THEMES[name]
    BG, CARD, BORDER, FREE, BUSY = t["BG"], t["CARD"], t["BORDER"], t["FREE"], t["BUSY"]
    MUTED, TEXT, ACCENT, TILE, SEATLBL, STATIC = t["MUTED"], t["TEXT"], t["ACCENT"], t["TILE"], t["SEATLBL"], t["STATIC"]


apply_theme("dark")

TEXTS = {
    "en": dict(subtitle="real-time seat availability", demo="DEMO", avail="AVAILABLE SEATS",
               of=lambda n: f"of {n} seats", free="FREE", occ="OCCUPIED", pct="OCCUPANCY",
               footer_blur="Faces anonymized  •  YOLO person detection + seat zones",
               footer="YOLO person detection + seat zones", timeline="Free seats over time",
               cam="Camera view with detection"),
    "he": dict(subtitle="זמינות מושבים בזמן אמת", demo="הדגמה", avail="מושבים פנויים",
               of=lambda n: f"מתוך {n} מושבים", free="פנוי", occ="תפוס", pct="תפוסה",
               footer_blur="הפנים מטושטשות  •  זיהוי אנשים באמצעות YOLO ואזורי ישיבה",
               footer="זיהוי אנשים באמצעות YOLO ואזורי ישיבה", timeline="מושבים פנויים לאורך זמן",
               cam="מבט מהמצלמה עם זיהוי"),
}

# ---- fonts -----------------------------------------------------------------------
_fonts = {}


def font(size, bold=False, weight=None, hebrew=False):
    key = (size, bold, weight, hebrew, THEME, LANG)
    if key in _fonts:
        return _fonts[key]
    if THEME == "apple":
        path = "/System/Library/Fonts/SFHebrew.ttf" if hebrew else "/System/Library/Fonts/SFNS.ttf"
        f = ImageFont.truetype(path, size)
        f.set_variation_by_name(weight or ("Semibold" if bold else "Regular"))
    elif LANG == "he":  # Helvetica Neue has no Hebrew glyphs
        path = "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else "/System/Library/Fonts/Supplemental/Arial.ttf"
        f = ImageFont.truetype(path, size)
    else:
        f = ImageFont.truetype("/System/Library/Fonts/HelveticaNeue.ttc", size, index=1 if bold else 0)
    _fonts[key] = f
    return f


def _is_heb(ch):
    return "֐" <= ch <= "׿"


def _runs(visual):
    """Split a visual-order string into (text, is_hebrew) runs; spaces join the previous run."""
    runs = []
    for ch in visual:
        heb = _is_heb(ch) if not ch.isspace() else (runs[-1][1] if runs else False)
        if runs and runs[-1][1] == heb:
            runs[-1][0] += ch
        else:
            runs.append([ch, heb])
    return runs


def text_width(d, text, size, bold=False, weight=None):
    if LANG == "he":
        vis = get_display(text)
        if THEME == "apple":
            return sum(d.textlength(t, font=font(size, bold, weight, hebrew=h)) for t, h in _runs(vis))
        return d.textlength(vis, font=font(size, bold, weight))
    return d.textlength(text, font=font(size, bold, weight))


def put_text(d, x, y, text, size, color, bold=False, right=False, weight=None):
    """Draw text with top at y. In Hebrew mode the string is reordered for display."""
    col = (color[2], color[1], color[0])
    if LANG != "he":
        d.text((x, y), text, font=font(size, bold, weight), fill=col, anchor="ra" if right else "la")
        return
    vis = get_display(text)
    if THEME != "apple":
        d.text((x, y), vis, font=font(size, bold, weight), fill=col, anchor="ra" if right else "la")
        return
    # SF Hebrew has no Latin/digits and SF has no Hebrew: draw each run with its own font
    base = y + font(size, bold, weight).getmetrics()[0]
    total = text_width(d, text, size, bold, weight)
    cx = x - total if right else x
    for t, h in _runs(vis):
        f = font(size, bold, weight, hebrew=h)
        d.text((cx, base), t, font=f, fill=col, anchor="ls")
        cx += d.textlength(t, font=f)


# ---- shapes ----------------------------------------------------------------------
@lru_cache(maxsize=None)
def rr_mask(w, h, r, ss=4):
    m = np.zeros((h * ss, w * ss), np.uint8)
    R = r * ss
    cv2.rectangle(m, (R, 0), (w * ss - R, h * ss), 255, -1)
    cv2.rectangle(m, (0, R), (w * ss, h * ss - R), 255, -1)
    for cx, cy in ((R, R), (w * ss - R, R), (R, h * ss - R), (w * ss - R, h * ss - R)):
        cv2.circle(m, (cx, cy), R, 255, -1)
    return cv2.resize(m, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0


def blend_rr(canvas, x, y, w, h, r, color, alpha=1.0):
    m = (rr_mask(w, h, r) * alpha)[..., None]
    roi = canvas[y:y + h, x:x + w]
    roi[:] = (roi * (1 - m) + np.array(color, np.float32) * m).astype(np.uint8)


def blend_rr_img(canvas, img, x, y, w, h, r):
    m = rr_mask(w, h, r)[..., None]
    roi = canvas[y:y + h, x:x + w]
    roi[:] = (roi * (1 - m) + img * m).astype(np.uint8)


def soft_shadow(canvas, x, y, w, h, r, dy=14, blur=26, strength=0.12):
    layer = np.zeros(canvas.shape[:2], np.float32)
    layer[y + dy:y + dy + h, x:x + w] = rr_mask(w, h, r)
    layer = cv2.GaussianBlur(layer, (0, 0), blur) * strength
    canvas[:] = (canvas * (1 - layer[..., None])).astype(np.uint8)


def card(img, x, y, w, h, radius=18):
    if STATIC:  # already part of the pre-rendered background
        return
    cv2.rectangle(img, (x + radius, y), (x + w - radius, y + h), CARD, -1)
    cv2.rectangle(img, (x, y + radius), (x + w, y + h - radius), CARD, -1)
    for cx, cy in ((x + radius, y + radius), (x + w - radius, y + radius),
                   (x + radius, y + h - radius), (x + w - radius, y + h - radius)):
        cv2.circle(img, (cx, cy), radius, CARD, -1, cv2.LINE_AA)


def pixelate_heads(frame, boxes):
    h, w = frame.shape[:2]
    for x1, y1, x2, y2 in boxes:
        bw, bh = x2 - x1, y2 - y1
        hx1, hx2 = int(max(x1 - 0.1 * bw, 0)), int(min(x2 + 0.1 * bw, w))
        hy1, hy2 = int(max(y1 - 0.05 * bh, 0)), int(min(y1 + 0.32 * bh, h))
        if hx2 - hx1 < 2 or hy2 - hy1 < 2:
            continue
        roi = frame[hy1:hy2, hx1:hx2]
        small = cv2.resize(roi, (max((hx2 - hx1) // 6, 1), max((hy2 - hy1) // 6, 1)), interpolation=cv2.INTER_LINEAR)
        frame[hy1:hy2, hx1:hx2] = cv2.resize(small, (hx2 - hx1, hy2 - hy1), interpolation=cv2.INTER_NEAREST)


def draw_footage(canvas, frame, boxes, seats, state, blur, blur_boxes=None):
    vh = int(frame.shape[0] * VID_W / frame.shape[1])
    s = VID_W / frame.shape[1]
    f = frame.copy()
    hb = boxes if blur_boxes is None else blur_boxes  # with a pose model, standing people are blurred but not boxed
    if blur and len(hb):
        pixelate_heads(f, hb)
    f = cv2.resize(f, (VID_W, vh), interpolation=cv2.INTER_CUBIC)
    overlay = f.copy()
    for seat, occ in zip(seats, state):
        pts = (np.array(seat["polygon"], float) * s).astype(np.int32)
        cv2.fillPoly(overlay, [pts], BUSY if occ else FREE)
    a = 0.30 if STATIC else 0.35
    f = cv2.addWeighted(overlay, a, f, 1 - a, 0)
    for seat, occ in zip(seats, state):
        pts = (np.array(seat["polygon"], float) * s).astype(np.int32)
        cv2.polylines(f, [pts], True, BUSY if occ else FREE, 2, cv2.LINE_AA)
    for x1, y1, x2, y2 in boxes:
        p1, p2 = (int(x1 * s), int(y1 * s)), (int(x2 * s), int(y2 * s))
        if STATIC:  # thin white box with a soft dark under-stroke so it reads on any background
            cv2.rectangle(f, p1, p2, (60, 60, 60), 3, cv2.LINE_AA)
            cv2.rectangle(f, p1, p2, ACCENT, 1, cv2.LINE_AA)
        else:
            cv2.rectangle(f, p1, p2, ACCENT, 1, cv2.LINE_AA)
    if STATIC:
        blend_rr_img(canvas, f, VID_X, VID_Y, VID_W, vh, 28)
    else:
        canvas[VID_Y:VID_Y + vh, VID_X:VID_X + VID_W] = f
        cv2.rectangle(canvas, (VID_X, VID_Y), (VID_X + VID_W, VID_Y + vh), BORDER, 2)
    return vh


def draw_map(canvas, seats, state, x, y, w, h):
    allp = np.array([p for s in seats for p in s["polygon"]], float)
    mn, mx = allp.min(axis=0), allp.max(axis=0)
    sc = min(w / (mx[0] - mn[0]), h / (mx[1] - mn[1]))
    ox = x + (w - (mx[0] - mn[0]) * sc) / 2
    oy = y + (h - (mx[1] - mn[1]) * sc) / 2
    cents = []
    overlay = canvas.copy()
    polys = []
    for seat, occ in zip(seats, state):
        pts = ((np.array(seat["polygon"], float) - mn) * sc + [ox, oy]).astype(np.int32)
        polys.append(pts)
        cv2.fillPoly(overlay, [pts], BUSY if occ else FREE)
        cents.append(pts.mean(axis=0))
    a = 0.75 if STATIC else 0.55
    canvas[:] = cv2.addWeighted(overlay, a, canvas, 1 - a, 0)
    for pts, occ in zip(polys, state):
        cv2.polylines(canvas, [pts], True, BUSY if occ else FREE, 2, cv2.LINE_AA)
    return cents


def draw_timeline(canvas, history, total_frames, n_seats, x, y, w, h):
    card(canvas, x, y, w, h)
    px, py, pw, ph = x + 40, y + 70, w - 80, h - 110
    for k in range(0, n_seats + 1, max(n_seats // 4, 1)):
        yy = int(py + ph - ph * k / n_seats)
        cv2.line(canvas, (px, yy), (px + pw, yy), BORDER, 1, cv2.LINE_AA)
    if len(history) > 1:
        pts = np.array([[px + pw * i / max(total_frames - 1, 1), py + ph - ph * v / n_seats]
                        for i, v in enumerate(history)], np.int32)
        area = np.vstack([pts, [[pts[-1][0], py + ph], [pts[0][0], py + ph]]])
        ov = canvas.copy()
        cv2.fillPoly(ov, [area], FREE)
        canvas[:] = cv2.addWeighted(ov, 0.18, canvas, 0.82, 0)
        cv2.polylines(canvas, [pts], False, FREE, 3, cv2.LINE_AA)
        if STATIC:
            cv2.circle(canvas, tuple(pts[-1]), 11, (255, 255, 255), -1, cv2.LINE_AA)
            cv2.circle(canvas, tuple(pts[-1]), 11, FREE, 3, cv2.LINE_AA)
        else:
            cv2.circle(canvas, tuple(pts[-1]), 7, FREE, -1, cv2.LINE_AA)
            cv2.circle(canvas, tuple(pts[-1]), 11, FREE, 2, cv2.LINE_AA)
    return px, py, pw, ph


def build_base(vh):
    """Static background for the light theme: soft shadows + white rounded cards."""
    base = np.full((H, W, 3), BG, np.uint8)
    tl_y = VID_Y + vh + 25
    rects = [(PANEL_X, PANEL_Y, PANEL_W, PANEL_H, 28), (VID_X, tl_y, 1100, H - tl_y - 40, 28),
             (VID_X, VID_Y, VID_W, vh, 28)]
    for x, y, w, h, r in rects:
        soft_shadow(base, x, y, w, h, r)
    for x, y, w, h, r in rects:
        blend_rr(base, x, y, w, h, r, CARD)
    return base


def render(args, sink=None):
    global LANG, VID_X, PANEL_X
    LANG = args.lang
    apply_theme(args.theme)
    he = LANG == "he"
    T = TEXTS[LANG]
    if he:  # mirror the layout for right-to-left reading
        VID_X, PANEL_X = W - 40 - VID_W, 40
    seats = json.load(open(args.seats))["seats"]
    n = len(seats)
    cap = cv2.VideoCapture(args.source)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25
    ok, first = cap.read()
    if not ok:
        raise SystemExit("could not read video")
    n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)

    def next_frame():  # stream the video (4K clips do not fit in memory) and loop it
        ok, f = cap.read()
        if not ok:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, f = cap.read()
        return f

    total = n_frames * args.loops
    vh = int(first.shape[0] * VID_W / first.shape[1])
    base = build_base(vh) if STATIC else None
    tracker = SeatTracker(seats, first.shape, args.min_overlap, args.debounce, args.release_seconds)
    device = pick_device(getattr(args, "device", "auto"))
    model = YOLO(args.model)
    pose_model = getattr(args, "pose_model", None)
    gate = PoseGate(YOLO(pose_model), getattr(args, "pose_imgsz", 1280), getattr(args, "pose_every", 3),
                    device=device) if pose_model and model.task != "pose" else None

    if sink is None:
        tmp = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False).name
        writer = cv2.VideoWriter(tmp, cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H))
    history, boxes, blur_boxes = [], [], None
    rgb = lambda c: (c[2], c[1], c[0])
    for gi in range(total):
        frame = next_frame()
        now = gi / fps
        if gi % args.every == 0:
            r = model.predict(frame, classes=[PERSON], conf=args.conf, imgsz=args.imgsz, device=device, verbose=False)[0]
            allb = r.boxes.xyxy.cpu().numpy() if len(r.boxes) else []
            if model.task == "pose":  # only seated people count; standing people are still blurred (if asked)
                boxes, standing = split_seated_standing(r)
                blur_boxes = allb
            elif gate is not None:  # plain model finds everyone, the pose gate drops the standing ones
                boxes, standing = gate.split(frame, allb)
                blur_boxes = allb
            else:
                boxes = allb
            tracker.update(boxes, now)
        state = tracker.state
        free = state.count(False)
        history.append(free)

        canvas = base.copy() if STATIC else np.full((H, W, 3), BG, np.uint8)
        draw_footage(canvas, frame, boxes, seats, state, not args.no_blur, blur_boxes)
        card(canvas, PANEL_X, PANEL_Y, PANEL_W, PANEL_H)
        cents = draw_map(canvas, seats, state, PANEL_X + 30, PANEL_Y + 330, PANEL_W - 60, 380)
        # occupancy bar
        bx, by, bw_, bh_ = PANEL_X + 40, PANEL_Y + 250, PANEL_W - 80, 14
        taken = n - free
        fw_ = int(bw_ * taken / n)
        x0 = bx + bw_ - fw_ if he else bx
        if STATIC:
            blend_rr(canvas, bx, by, bw_, bh_, 7, BORDER)
            if fw_ >= 14:
                blend_rr(canvas, x0, by, fw_, bh_, 7, BUSY)
        else:
            cv2.rectangle(canvas, (bx, by), (bx + bw_, by + bh_), BORDER, -1, cv2.LINE_AA)
            if taken:
                cv2.rectangle(canvas, (x0, by), (x0 + fw_, by + bh_), BUSY, -1, cv2.LINE_AA)
        # stat tiles
        ty = PANEL_Y + 740
        tiles = [(T["free"], str(free), FREE), (T["occ"], str(taken), BUSY), (T["pct"], f"{round(100 * taken / n)}%", TEXT)]
        tw = (PANEL_W - 80 - 2 * 16) // 3
        tile_x = [PANEL_X + 40 + (2 - i if he else i) * (tw + 16) for i in range(3)]
        for tx in tile_x:
            if STATIC:
                blend_rr(canvas, tx, ty, tw, 120, 22, TILE)
            else:
                cv2.rectangle(canvas, (tx, ty), (tx + tw, ty + 120), TILE, -1, cv2.LINE_AA)
        tx0, ty0, tw0, th0 = draw_timeline(canvas, history, total, n, VID_X, VID_Y + vh + 25, 1100,
                                           H - (VID_Y + vh + 25) - 40)
        # header pill + camera label pill (light theme)
        pill_x = 40 if he else W - 40 - 280
        if STATIC:
            blend_rr(canvas, pill_x, 26, 280, 56, 28, CARD)
            blend_rr(canvas, pill_x, 26, 280, 56, 28, BORDER, 0.55)
        cam_text = T["cam"]
        cam_pill = None
        if STATIC:
            tmp_d = ImageDraw.Draw(Image.new("RGB", (4, 4)))
            cw = int(text_width(tmp_d, cam_text, 18, True)) + 36
            cx = VID_X + VID_W - 16 - cw if he else VID_X + 16
            cam_pill = (cx, VID_Y + vh - 54, cw, 38)
            blend_rr(canvas, *cam_pill, 19, (255, 255, 255), 0.88)

        img = Image.fromarray(canvas[:, :, ::-1])
        d = ImageDraw.Draw(img)

        sec = gi / fps
        clock = f"{int(sec // 60):02d}:{int(sec % 60):02d}"
        tsz = 40
        if he:
            put_text(d, W - 40, 28, args.title, tsz, TEXT, bold=True, right=True)
            tw_title = text_width(d, args.title, tsz, True)
            put_text(d, W - 40 - tw_title - 24, 40, T["subtitle"], 26, MUTED, right=True)
        else:
            put_text(d, 40, 28, args.title, tsz, TEXT, bold=True)
            tw_title = text_width(d, args.title, tsz, True)
            put_text(d, 40 + tw_title + 24, 40, T["subtitle"], 26, MUTED)
        # DEMO tag + clock
        dx = pill_x + 24 if STATIC else (40 if he else W - 340)
        dy = 54 if STATIC else 53
        d.ellipse((dx, dy - 9, dx + 18, dy + 9), fill=rgb(FREE if STATIC else ACCENT))
        dsz = 26 if STATIC else 30
        put_text(d, dx + 30, 38 if STATIC else 36, T["demo"], dsz, TEXT, bold=True)
        demo_w = text_width(d, T["demo"], dsz, True)
        put_text(d, dx + 30 + demo_w + 18, 40, clock, 24 if STATIC else 28, MUTED)

        lx = PANEL_X + PANEL_W - 40 if he else PANEL_X + 40  # panel text edge
        put_text(d, lx, PANEL_Y + 32, T["avail"], 22, MUTED, bold=True, right=he)
        big = font(150, True, "Light" if STATIC else None)
        d.text((lx, PANEL_Y + 62), str(free), font=big, fill=rgb(FREE if free else BUSY), anchor="ra" if he else "la")
        fw = d.textlength(str(free), font=big)
        if he:
            put_text(d, lx - fw - 24, PANEL_Y + 160, T["of"](n), 34, MUTED, right=True)
        else:
            put_text(d, PANEL_X + 60 + fw, PANEL_Y + 160, T["of"](n), 34, MUTED)
        for (label, val, col), tx in zip(tiles, tile_x):
            if he:
                put_text(d, tx + tw - 16, ty + 14, label, 17, MUTED, bold=True, right=True)
                d.text((tx + tw - 16, ty + 44), val, font=font(54, True), fill=rgb(col), anchor="ra")
            else:
                put_text(d, tx + 16, ty + 14, label, 17, MUTED, bold=True)
                d.text((tx + 16, ty + 44), val, font=font(54, True), fill=rgb(col))
        for seat, c in zip(seats, cents):
            d.text((c[0], c[1]), seat["id"], font=font(11, True), fill=rgb(SEATLBL), anchor="mm")
        put_text(d, lx, PANEL_Y + PANEL_H - 40, T["footer"] if args.no_blur else T["footer_blur"], 17, MUTED, right=he)
        for k in (0, n // 2, n):
            d.text((tx0 - 12, ty0 + th0 - th0 * k / n), str(k), font=font(15), fill=rgb(MUTED), anchor="rm")
        if he:
            put_text(d, VID_X + 1100 - 40, VID_Y + vh + 25 + 22, T["timeline"], 24, TEXT, bold=True, right=True)
        else:
            put_text(d, tx0, VID_Y + vh + 25 + 22, T["timeline"], 24, TEXT, bold=True)
        if cam_pill:
            cx, cy, cw, ch = cam_pill
            if he:
                put_text(d, cx + cw - 18, cy + 8, cam_text, 18, TEXT, bold=True, right=True)
            else:
                put_text(d, cx + 18, cy + 8, cam_text, 18, TEXT, bold=True)
        elif he:
            put_text(d, VID_X + VID_W - 14, VID_Y + vh - 34, cam_text, 18, TEXT, bold=True, right=True)
        else:
            put_text(d, VID_X + 4, VID_Y + vh - 34, cam_text, 18, TEXT, bold=True)
        out_frame = np.array(img)[:, :, ::-1]
        if sink is not None:
            sink(gi, out_frame, list(state))
        else:
            writer.write(out_frame)
    if sink is not None:
        return fps
    writer.release()

    ff = imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", tmp, "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-crf", "17", "-movflags", "+faststart", args.out], check=True)
    os.remove(tmp)
    print(f"wrote {args.out}  ({total} frames, {total / fps:.0f}s)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--seats", required=True)
    ap.add_argument("--out", default="pitch.mp4")
    ap.add_argument("--title", default="Study Sight")
    ap.add_argument("--model", default="models/yolo26m.pt")
    ap.add_argument("--imgsz", type=int, default=960)
    ap.add_argument("--device", default="auto", help="auto (CUDA, else Apple GPU, else CPU), cpu, mps, cuda")
    ap.add_argument("--pose-model", help="pose model; people it sees standing are not counted (see study_sight.posture)")
    ap.add_argument("--pose-imgsz", type=int, default=1280)
    ap.add_argument("--pose-every", type=int, default=3, help="run the pose model every Nth processed frame")
    ap.add_argument("--conf", type=float, default=0.35)
    ap.add_argument("--min-overlap", type=float, default=0.15)
    ap.add_argument("--debounce", type=int, default=3)
    ap.add_argument("--release-seconds", type=float, default=5.0)
    ap.add_argument("--every", type=int, default=3, help="run the model on every Nth frame")
    ap.add_argument("--loops", type=int, default=2, help="repeat the clip N times to make the video longer")
    ap.add_argument("--theme", choices=list(THEMES), default="dark", help="dark (default) or apple (light, friendly)")
    ap.add_argument("--lang", choices=["en", "he"], default="en", help="UI language (he = Hebrew, right-to-left layout)")
    ap.add_argument("--no-blur", action="store_true", help="do NOT pixelate heads (only for footage you may show)")
    render(ap.parse_args())


if __name__ == "__main__":
    main()
