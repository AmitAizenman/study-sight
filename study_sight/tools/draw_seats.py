"""Draw one polygon per seat on a frame from your camera/video and save to a seats JSON file.

Usage:  python -m study_sight.tools.draw_seats --source video.mp4 [--out configs/seats/seats.json]
Keys:   left-click = add point | Enter = finish seat | u = undo point
        d = delete last seat   | s = save & quit      | q/Esc = quit w/o saving
"""
import argparse
import json

import cv2
import numpy as np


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
    ap.add_argument("--source", required=True, help="video path or camera index")
    ap.add_argument("--out", default="configs/seats/seats.json")
    args = ap.parse_args()

    frame = grab_frame(args.source)
    seats, current = [], []

    def on_mouse(event, x, y, *_):
        if event == cv2.EVENT_LBUTTONDOWN:
            current.append([x, y])

    win = "draw seats"
    cv2.namedWindow(win)
    cv2.setMouseCallback(win, on_mouse)

    while True:
        view = frame.copy()
        for s in seats:
            pts = np.array(s["polygon"], np.int32)
            cv2.polylines(view, [pts], True, (0, 200, 0), 2)
            cv2.putText(view, s["id"], tuple(pts[0]), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 200, 0), 2)
        if current:
            cv2.polylines(view, [np.array(current, np.int32)], False, (0, 200, 255), 2)
            for p in current:
                cv2.circle(view, tuple(p), 4, (0, 200, 255), -1)
        cv2.putText(view, f"seats: {len(seats)} | Enter=finish seat s=save u=undo d=del q=quit",
                    (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        cv2.imshow(win, view)
        key = cv2.waitKey(30) & 0xFF
        if key == 13 and len(current) >= 3:  # Enter
            seats.append({"id": f"S{len(seats) + 1}", "polygon": current.copy()})
            current.clear()
        elif key == ord("u") and current:
            current.pop()
        elif key == ord("d") and seats:
            seats.pop()
        elif key == ord("s"):
            with open(args.out, "w") as f:
                json.dump({"seats": seats}, f, indent=2)
            print(f"Saved {len(seats)} seats to {args.out}")
            break
        elif key in (ord("q"), 27):
            break
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
