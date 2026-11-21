"""Detect which seats are occupied using YOLO (people) + fixed seat polygons.

Privacy: only per-seat free/occupied state is written (runtime/status.json). No frames are
stored unless you explicitly pass --out-video.

Usage (from the project root):
  python -m study_sight.monitor --source video.mp4 --seats configs/seats/classroom.json --show
  python -m study_sight.monitor --source 0 --seats configs/seats/classroom.json --show   # webcam
"""
import argparse
import json
import time

import cv2
import numpy as np
from ultralytics import YOLO

from study_sight.core import PERSON, pick_device, write_status
from study_sight.fixed_zones import SeatTracker
from study_sight.posture import PoseGate, split_seated_standing


def annotate(frame, boxes, seats, state, scale, label_scale, standing=()):
    """Annotated copy of `frame` (boxes + coloured seats + free count), drawn at `scale` of the frame size.

    Same look as SeatTracker.draw, but it blends all seats in one pass and can draw on a downscaled frame,
    which matters for 4K video (SeatTracker.draw copies the whole frame once per seat).
    """
    if scale != 1.0:
        frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    th = max(1, round(2 * scale))
    for x1, y1, x2, y2 in standing:  # standing people (pose mode): grey, not counted
        cv2.rectangle(frame, (int(x1 * scale), int(y1 * scale)), (int(x2 * scale), int(y2 * scale)), (160, 160, 160), 1)
    for x1, y1, x2, y2 in boxes:
        cv2.rectangle(frame, (int(x1 * scale), int(y1 * scale)), (int(x2 * scale), int(y2 * scale)), (255, 200, 0), 1)
    polys = [np.round(np.array(s["polygon"], np.float32) * scale).astype(np.int32) for s in seats]
    colors = [(0, 0, 255) if occ else (0, 200, 0) for occ in state]
    overlay = frame.copy()
    for pts, color in zip(polys, colors):
        cv2.fillPoly(overlay, [pts], color)
    cv2.addWeighted(overlay, 0.35, frame, 0.65, 0, frame)
    for s, pts, color, occ in zip(seats, polys, colors, state):
        cv2.polylines(frame, [pts], True, color, th)
        cv2.putText(frame, f'{s["id"]}:{"taken" if occ else "free"}', tuple(int(v) for v in pts[0]),
                    cv2.FONT_HERSHEY_SIMPLEX, label_scale * max(scale, 0.6), (255, 255, 255), 1, cv2.LINE_AA)
    cv2.putText(frame, f"free {state.count(False)}/{len(state)}", (10, 28),
                cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
    return frame


def detect(model, frame, args, gate=None):
    """(boxes that count, standing boxes that do not).

    Plain model + `gate` (PoseGate): the plain model's boxes count unless the pose model saw them standing.
    A pose model used as --model: only seated people count. A plain model alone: everyone counts.
    """
    res = model.predict(frame, classes=[PERSON], conf=args.conf, imgsz=args.imgsz, device=args.device, verbose=False)[0]
    if model.task == "pose":
        return split_seated_standing(res)
    boxes = res.boxes.xyxy.cpu().numpy() if len(res.boxes) else []
    if gate is not None:
        return gate.split(frame, boxes)
    return boxes, []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, help="video path or camera index")
    ap.add_argument("--seats", required=True, help="seat polygons JSON, e.g. configs/seats/classroom.json")
    ap.add_argument("--model", default="models/yolo11n.pt")
    ap.add_argument("--conf", type=float, default=0.35)
    ap.add_argument("--imgsz", type=int, default=640, help="inference size; larger helps small people")
    ap.add_argument("--device", default="auto", help="auto (CUDA, else Apple GPU 'mps', else CPU), cpu, mps, cuda, 0 ...")
    ap.add_argument("--pose-model", help="optional YOLO pose model (e.g. models/yolo26m-pose.pt): people it sees standing "
                                         "are not counted; --model keeps finding all the people")
    ap.add_argument("--pose-imgsz", type=int, default=1280, help="inference size of the pose model")
    ap.add_argument("--pose-every", type=int, default=3,
                    help="run the pose model on every Nth processed frame only (it is the expensive part)")
    ap.add_argument("--min-overlap", type=float, default=0.15,
                    help="fraction of seat polygon covered by a person to count as occupied")
    ap.add_argument("--debounce", type=int, default=15, help="frames a person must be seen to mark a seat occupied")
    ap.add_argument("--release-seconds", type=float, default=5.0,
                    help="seconds without any detection before an occupied seat becomes free")
    ap.add_argument("--status-file", default="runtime/status.json")
    ap.add_argument("--out-video", help="optional annotated video (stores images!)")
    ap.add_argument("--out-scale", type=float, default=1.0,
                    help="size of the annotated frames as a fraction of the source, for --out-video and --show "
                         "(e.g. 0.5 for 4K video: much faster, smaller file)")
    ap.add_argument("--out-image", help="image mode only: save annotated image (stores images!)")
    ap.add_argument("--label-scale", type=float, default=0.35, help="seat label text size")
    ap.add_argument("--every", type=int, default=1,
                    help="run the model on every Nth frame only (faster; --debounce then counts processed frames)")
    ap.add_argument("--realtime", action="store_true", help="video files: play at the video's own speed (for the dashboard)")
    ap.add_argument("--loop", action="store_true", help="video files: restart when the video ends (Ctrl+C to stop)")
    ap.add_argument("--show", action="store_true")
    args = ap.parse_args()
    if not 0 < args.out_scale <= 1:
        ap.error("--out-scale must be in (0, 1]")

    with open(args.seats) as f:
        seats = json.load(f)["seats"]
    src = int(args.source) if args.source.isdigit() else args.source
    cap = cv2.VideoCapture(src)
    ok, frame = cap.read()
    if not ok:
        raise SystemExit(f"Could not read from {args.source!r}")

    tracker = SeatTracker(seats, frame.shape, args.min_overlap, args.debounce, args.release_seconds)
    args.device = pick_device(args.device)
    model = YOLO(args.model)
    gate = None
    if model.task == "pose":
        print("pose model: only seated people count, standing people are ignored (drawn grey)")
    elif args.pose_model:
        gate = PoseGate(YOLO(args.pose_model), args.pose_imgsz, args.pose_every, device=args.device)
        print(f"device {args.device}; {args.model} finds people, {args.pose_model} (every {args.pose_every}) "
              "drops standing ones (drawn grey)")
    if str(args.source).lower().endswith((".jpg", ".jpeg", ".png", ".bmp")):
        # single-image mode: one frame, so no debounce
        cap.release()
        tracker.debounce = 1
        boxes, standing = detect(model, frame, args, gate)
        state = tracker.update(boxes)
        write_status(args.status_file, seats, state)
        print({s["id"]: ("occupied" if o else "free") for s, o in zip(seats, state)})
        if args.show or args.out_image:
            out = annotate(frame, boxes, seats, state, 1.0, args.label_scale, standing)
            if args.out_image:
                cv2.imwrite(args.out_image, out)
            if args.show:
                cv2.imshow("seat monitor", out)
                cv2.waitKey(0)
        cv2.destroyAllWindows()
        return
    writer = None
    if args.out_video:
        fps = cap.get(cv2.CAP_PROP_FPS) or 25
        writer = cv2.VideoWriter(args.out_video, cv2.VideoWriter_fourcc(*"mp4v"), fps,
                                 (round(frame.shape[1] * args.out_scale), round(frame.shape[0] * args.out_scale)))
    last_written, last_status = 0.0, None
    is_file = not str(args.source).isdigit()
    fps_in = cap.get(cv2.CAP_PROP_FPS) or 25
    frame_idx, t0 = 0, time.time()
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) if is_file else 0
    last_progress = 0.0
    boxes, standing = [], []
    while ok:
        now = frame_idx / fps_in if is_file else time.time() - t0
        if frame_idx % args.every == 0:  # run the model only on every Nth frame
            boxes, standing = detect(model, frame, args, gate)
            state = tracker.update(boxes, now)
        else:  # in-between frames: keep the last detections and seat states
            state = tracker.state
        frame_idx += 1
        if state != last_status or time.time() - last_written > 5:
            write_status(args.status_file, seats, state)
            last_status, last_written = list(state), time.time()
        if args.show or writer:
            out = annotate(frame, boxes, seats, state, args.out_scale, args.label_scale, standing)
            if writer:
                writer.write(out)
            if args.show:
                cv2.imshow("seat monitor", out)
                if cv2.waitKey(1) & 0xFF in (ord("q"), 27):
                    break
        if is_file and time.time() - last_progress >= 1.0:  # progress line for video files, once a second
            last_progress = time.time()
            done = frame_idx % total if (args.loop and total) else frame_idx
            rate = frame_idx / max(last_progress - t0, 1e-6)
            if total and not args.loop:
                eta = (total - frame_idx) / max(rate, 1e-6)
                print(f"\rframe {frame_idx}/{total} ({100 * frame_idx / total:.0f}%)  {rate:.1f} fps  eta {eta:.0f}s   ",
                      end="", flush=True)
            else:
                print(f"\rframe {done}/{total or '?'}  {rate:.1f} fps   ", end="", flush=True)
        if args.realtime and is_file:  # play at the video's own speed instead of as fast as possible
            ahead = t0 + frame_idx / fps_in - time.time()
            if ahead > 0:
                time.sleep(ahead)
        ok, frame = cap.read()
        if not ok and args.loop and is_file:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = cap.read()
    cap.release()
    if writer:
        writer.release()
        print(f"\nsaved {args.out_video}")
    elif is_file:
        print()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
