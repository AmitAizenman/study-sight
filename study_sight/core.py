"""Shared constants and helpers used by every monitor variant."""
import json
import os
import time

PERSON = 0  # COCO class id for "person"


def pick_device(name="auto"):
    """'auto' -> the fastest backend available: CUDA GPU, Apple GPU (mps), else CPU. Anything else is passed through."""
    if name != "auto":
        return name
    import torch
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def write_status(path, seats, state):
    data = {"updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "free": state.count(False), "total": len(state),
            "seats": {s["id"]: ("occupied" if o else "free") for s, o in zip(seats, state)}}
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)  # atomic so readers never see a half-written file
