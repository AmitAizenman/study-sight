"""Edit existing seat polygons instead of redrawing them.

Usage:  python -m study_sight.tools.edit_seats --source video.mp4 --seats configs/seats/classroom.json [--out ...]

Mouse:  drag a corner      = reshape that seat
        drag inside a seat = move the whole seat
        click empty space  = deselect (or add a point while drawing a new seat)
Keys:   + / -   grow / shrink the selected seat (5% around its center)
        n       draw a new seat (click corners, Enter to finish)
        d       delete the selected seat
        s       save (the old file is kept as <name>.bak) | q / Esc quit without saving
"""
import argparse
import json
import os
import shutil

import cv2
import numpy as np

HANDLE = 9  # px radius for grabbing a corner


def scale_poly(poly, factor):
    pts = np.array(poly, float)
    c = pts.mean(axis=0)
    return [[int(round(x)), int(round(y))] for x, y in (c + (pts - c) * factor)]


def grab_frame(source):
    src = int(source) if source.isdigit() else source
    cap = cv2.VideoCapture(src)
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise SystemExit(f"Could not read a frame from {source!r}")
    return frame


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--seats", required=True)
    ap.add_argument("--out", help="default: overwrite --seats (a .bak copy is kept)")
    ap.add_argument("--label-scale", type=float, default=0.4)
    args = ap.parse_args()
    out = args.out or args.seats

    frame = grab_frame(args.source)
    seats = json.load(open(args.seats))["seats"]
    sel = None          # selected seat index
    drag = None         # ("vertex", i, j) or ("move", i, (x, y))
    new_pts = None      # list while drawing a new seat, else None

    def hit_vertex(x, y):
        order = ([sel] if sel is not None else []) + [i for i in range(len(seats)) if i != sel]
        for i in order:
            for j, (px, py) in enumerate(seats[i]["polygon"]):
                if (px - x) ** 2 + (py - y) ** 2 <= HANDLE ** 2:
                    return i, j
        return None

    def hit_inside(x, y):
        for i in reversed(range(len(seats))):
            pts = np.array(seats[i]["polygon"], np.int32)
            if cv2.pointPolygonTest(pts, (float(x), float(y)), False) >= 0:
                return i
        return None

    def on_mouse(event, x, y, flags, _):
        nonlocal sel, drag
        if event == cv2.EVENT_LBUTTONDOWN:
            if new_pts is not None:
                new_pts.append([x, y])
                return
            v = hit_vertex(x, y)
            if v:
                sel, drag = v[0], ("vertex", v[0], v[1])
                return
            i = hit_inside(x, y)
            sel = i
            drag = ("move", i, (x, y)) if i is not None else None
        elif event == cv2.EVENT_MOUSEMOVE and drag:
            kind, i, extra = drag
            if kind == "vertex":
                seats[i]["polygon"][extra] = [x, y]
            else:
                dx, dy = x - extra[0], y - extra[1]
                seats[i]["polygon"] = [[px + dx, py + dy] for px, py in seats[i]["polygon"]]
                drag = ("move", i, (x, y))
        elif event == cv2.EVENT_LBUTTONUP:
            drag = None

    win = "edit seats"
    cv2.namedWindow(win)
    cv2.setMouseCallback(win, on_mouse)
    while True:
        view = frame.copy()
        for i, s in enumerate(seats):
            pts = np.array(s["polygon"], np.int32)
            color = (0, 220, 255) if i == sel else (0, 200, 0)
            cv2.polylines(view, [pts], True, color, 2 if i == sel else 1)
            cv2.putText(view, s["id"], tuple(pts[0]), cv2.FONT_HERSHEY_SIMPLEX,
                        args.label_scale, (255, 255, 255), 1, cv2.LINE_AA)
            if i == sel:
                for p in pts:
                    cv2.circle(view, tuple(int(v) for v in p), 4, color, -1)
        if new_pts:
            cv2.polylines(view, [np.array(new_pts, np.int32)], False, (255, 150, 0), 2)
        hint = "drawing new seat: click corners, Enter=finish" if new_pts is not None else \
            "drag corner/seat | +/- size | n new | d delete | s save | q quit"
        cv2.putText(view, hint, (8, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.imshow(win, view)
        key = cv2.waitKey(20) & 0xFF
        if new_pts is not None and key == 13 and len(new_pts) >= 3:
            nums = [int(s["id"][1:]) for s in seats if s["id"][1:].isdigit()]
            seats.append({"id": f"S{max(nums, default=0) + 1}", "polygon": new_pts})
            sel, new_pts = len(seats) - 1, None
        elif key in (ord("+"), ord("=")) and sel is not None:
            seats[sel]["polygon"] = scale_poly(seats[sel]["polygon"], 1.05)
        elif key in (ord("-"), ord("_")) and sel is not None:
            seats[sel]["polygon"] = scale_poly(seats[sel]["polygon"], 0.95)
        elif key == ord("n"):
            new_pts, sel = [], None
        elif key == ord("d") and sel is not None:
            seats.pop(sel)
            sel = None
        elif key == ord("s"):
            if os.path.exists(out):
                shutil.copyfile(out, out + ".bak")
            with open(out, "w") as f:
                json.dump({"seats": seats}, f, indent=2)
            print(f"Saved {len(seats)} seats to {out} (previous version: {out}.bak)")
            break
        elif key in (ord("q"), 27):
            break
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
