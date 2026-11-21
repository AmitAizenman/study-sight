"""Fixed-zone occupancy: every seat is a polygon that never moves.

This is the original algorithm. Keep it as the reference; adaptive variants live in their own modules.
"""
import cv2
import numpy as np


class SeatTracker:
    """Per-seat occupancy.

    A seat becomes occupied after `debounce` consecutive frames with a person on it.
    Once occupied it stays occupied until NO person has been seen on it for
    `release_seconds` (so brief detection misses don't flip it to free).
    """

    def __init__(self, seats, shape, min_overlap, debounce, release_seconds=5.0):
        h, w = shape[:2]
        self.seats = seats
        self.shape = (h, w)
        self.min_overlap = min_overlap
        self.debounce = debounce
        self.release_seconds = release_seconds
        self.masks, self.areas = [], []
        for s in seats:
            m = np.zeros((h, w), np.uint8)
            cv2.fillPoly(m, [np.array(s["polygon"], np.int32)], 1)
            self.masks.append(m.astype(bool))
            self.areas.append(max(int(m.sum()), 1))
        self.state = [False] * len(seats)
        self.streak = [0] * len(seats)
        self.last_seen = [float("-inf")] * len(seats)

    def update(self, person_boxes, now=0.0):
        """`now` = current time in seconds (video time for files, wall time for live)."""
        h, w = self.shape
        boxes_mask = np.zeros((h, w), bool)
        for x1, y1, x2, y2 in person_boxes:
            # a seated person's box overlaps the seat mostly in its lower part
            top = int(y1 + 0.4 * (y2 - y1))
            boxes_mask[max(top, 0):min(int(y2), h), max(int(x1), 0):min(int(x2), w)] = True
        for i, m in enumerate(self.masks):
            hit = (m & boxes_mask).sum() / self.areas[i] >= self.min_overlap
            if hit:
                self.last_seen[i] = now
                self.streak[i] += 1
                if not self.state[i] and self.streak[i] >= self.debounce:
                    self.state[i] = True
            else:
                self.streak[i] = 0
                if self.state[i] and now - self.last_seen[i] >= self.release_seconds:
                    self.state[i] = False
        return self.state

    def draw(self, frame, label_scale=0.35):
        for s, occ in zip(self.seats, self.state):
            color = (0, 0, 255) if occ else (0, 200, 0)
            pts = np.array(s["polygon"], np.int32)
            overlay = frame.copy()
            cv2.fillPoly(overlay, [pts], color)
            cv2.addWeighted(overlay, 0.35, frame, 0.65, 0, frame)
            cv2.polylines(frame, [pts], True, color, 2)
            cv2.putText(frame, f'{s["id"]}:{"taken" if occ else "free"}', tuple(pts[0]),
                        cv2.FONT_HERSHEY_SIMPLEX, label_scale, (255, 255, 255), 1, cv2.LINE_AA)
        free = self.state.count(False)
        cv2.putText(frame, f"free {free}/{len(self.state)}", (10, 28),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
