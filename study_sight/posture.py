"""Tell standing people from seated ones using a YOLO *pose* model (COCO keypoints).

The fixed-zone tracker only needs person boxes, so this module just filters the boxes: seated people are passed
on to SeatTracker, standing people are returned separately (the monitor draws them grey and does not count them).

Rule of thumb, all measured relative to the person's torso length (shoulder-hip distance) so it does not depend on
how big the person looks on the frame:
  standing  = knees clearly below the hips and legs extended (hips -> knees >= STAND_KNEE_RATIO torsos, or
              hips -> ankles >= STAND_LEG_RATIO torsos). When the torso is cut off by the frame edge, the same idea
              is measured against the box width instead (hips -> knees), or both ankles are seen with high
              confidence on a tall box.
  seated    = everything else (legs hidden under a table give low knee/ankle confidence, and a seated person
              whose legs are visible has knees about level with the hips).
"""
import numpy as np

# COCO keypoint indices
L_SH, R_SH, L_HIP, R_HIP, L_KNEE, R_KNEE, L_ANK, R_ANK = 5, 6, 11, 12, 13, 14, 15, 16

KP_CONF = 0.5           # a keypoint counts as seen above this confidence
STAND_KNEE_RATIO = 0.35  # vertical hips->knees distance in torso lengths
STAND_LEG_RATIO = 0.9    # vertical hips->ankles distance in torso lengths
EDGE_KNEE_RATIO = 0.45   # fallback (no torso): vertical hips->knees distance in box widths
EDGE_ANKLE_CONF = 0.8    # fallback: both ankles at least this confident ...
EDGE_MIN_ASPECT = 1.4    # ... and box height / width at least this


def is_standing(box, kpts):
    """box: (x1, y1, x2, y2); kpts: (17, 3) array of x, y, confidence."""
    k = np.asarray(kpts, dtype=np.float32)
    seen = lambda ids: bool((k[ids, 2] > KP_CONF).all())
    mid = lambda ids: k[ids, :2].mean(axis=0)
    if seen([L_SH, R_SH]) and seen([L_HIP, R_HIP]):
        torso = float(np.hypot(*(mid([L_SH, R_SH]) - mid([L_HIP, R_HIP]))))
        if torso > 1e-3:
            hip_y = mid([L_HIP, R_HIP])[1]
            if seen([L_KNEE, R_KNEE]) and (mid([L_KNEE, R_KNEE])[1] - hip_y) / torso >= STAND_KNEE_RATIO:
                return True
            if seen([L_ANK, R_ANK]) and (mid([L_ANK, R_ANK])[1] - hip_y) / torso >= STAND_LEG_RATIO:
                return True
            return False
    x1, y1, x2, y2 = box
    width = max(x2 - x1, 1e-6)
    aspect = (y2 - y1) / width
    if seen([L_HIP, R_HIP]) and seen([L_KNEE, R_KNEE]):
        if (mid([L_KNEE, R_KNEE])[1] - mid([L_HIP, R_HIP])[1]) / width >= EDGE_KNEE_RATIO:
            return True
    return bool((k[[L_ANK, R_ANK], 2] > EDGE_ANKLE_CONF).all() and aspect >= EDGE_MIN_ASPECT)


def split_seated_standing(result):
    """Ultralytics pose result -> (seated boxes, standing boxes) as float arrays of shape (n, 4)."""
    if result.keypoints is None or len(result.boxes) == 0:
        return np.zeros((0, 4), np.float32), np.zeros((0, 4), np.float32)
    boxes = result.boxes.xyxy.cpu().numpy()
    kpts = result.keypoints.data.cpu().numpy()
    standing = np.array([is_standing(b, k) for b, k in zip(boxes, kpts)], dtype=bool)
    return boxes[~standing], boxes[standing]


def _iou(a, b):
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


class PoseGate:
    """Two-model standing filter: a light detector finds every person, a pose model only spots the standing ones.

    A pose model alone misses people who are mostly hidden (head and shoulders above a desk), and those are
    exactly the seated people we want to count. So the detector's boxes are the ground truth for "a person is
    here", and a box is dropped only when the pose model found a *standing* person at the same place.

    The pose model is the expensive part, so it runs only on every `every`-th call; standing boxes found by it
    are matched (IoU) against the detector's boxes of the next calls, which is fine because people barely move
    between processed frames.
    """

    def __init__(self, pose_model, imgsz=1280, every=3, conf=0.3, match_iou=0.3, device=None):
        self.model, self.imgsz, self.every, self.conf = pose_model, imgsz, max(1, every), conf
        self.match_iou, self.device = match_iou, device
        self.calls = 0
        self.standing = np.zeros((0, 4), np.float32)

    def split(self, frame, boxes):
        """boxes: detector boxes (n, 4). Returns (seated boxes, standing boxes)."""
        if self.calls % self.every == 0:
            kw = {"device": self.device} if self.device else {}
            res = self.model.predict(frame, conf=self.conf, imgsz=self.imgsz, verbose=False, **kw)[0]
            self.standing = split_seated_standing(res)[1]
        self.calls += 1
        boxes = np.asarray(boxes, dtype=np.float32).reshape(-1, 4)
        if len(boxes) == 0 or len(self.standing) == 0:
            return boxes, np.zeros((0, 4), np.float32)
        stand = np.array([max(_iou(b, s) for s in self.standing) >= self.match_iou for b in boxes], dtype=bool)
        return boxes[~stand], boxes[stand]
