"""Run the same seat polygons over many images (e.g. one camera at several times).

  python -m study_sight.tools.batch_images --seats configs/seats/iiserb_cam2.json --glob "external_data/iiserb_library/*/*Camera2_*.jpg"
Add --out-dir annotated/ to save annotated copies (stores images!).
"""
import argparse
import glob
import json
import os

import cv2

from study_sight.core import PERSON
from study_sight.fixed_zones import SeatTracker
from ultralytics import YOLO


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seats", required=True)
    ap.add_argument("--glob", required=True)
    ap.add_argument("--model", default="models/yolo11n.pt")
    ap.add_argument("--conf", type=float, default=0.35)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--min-overlap", type=float, default=0.15)
    ap.add_argument("--out-dir")
    a = ap.parse_args()

    seats = json.load(open(a.seats))["seats"]
    paths = sorted(glob.glob(a.glob))
    if not paths:
        raise SystemExit("no images matched")
    model = YOLO(a.model)
    if a.out_dir:
        os.makedirs(a.out_dir, exist_ok=True)
    for p in paths:
        img = cv2.imread(p)
        tracker = SeatTracker(seats, img.shape, a.min_overlap, 1)
        res = model.predict(img, classes=[PERSON], conf=a.conf, imgsz=a.imgsz, verbose=False)[0]
        boxes = res.boxes.xyxy.cpu().numpy() if len(res.boxes) else []
        state = tracker.update(boxes)
        label = os.path.basename(os.path.dirname(p))
        print(f"{label}  {img.shape[1]}x{img.shape[0]}  people={len(boxes)}  " +
              "  ".join(f'{s["id"]}={"OCC" if o else "free"}' for s, o in zip(seats, state)))
        if a.out_dir:
            for x1, y1, x2, y2 in boxes:
                cv2.rectangle(img, (int(x1), int(y1)), (int(x2), int(y2)), (255, 200, 0), 1)
            tracker.draw(img)
            cv2.imwrite(os.path.join(a.out_dir, f"{label}_{os.path.basename(p)[:20].strip()}.jpg"), img)


if __name__ == "__main__":
    main()
