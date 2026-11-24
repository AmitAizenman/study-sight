# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Study Sight reports which seats in a study area are free or taken from a fixed camera. YOLO detects people, each seat is a hand-drawn polygon, and a seat is occupied when a person box overlaps it. Only seat status is stored, never images.

## Commands

Run everything from the project root, as modules (`python -m study_sight...`), because imports are `study_sight.*` and default paths (`models/`, `configs/`, `runtime/`) are relative to the root.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt     # core
.venv/bin/pip install -r business/requirements.txt                         # only for business

# draw / edit seat polygons on a frame of the video
.venv/bin/python -m study_sight.tools.draw_seats --source VIDEO --out configs/seats/mycam.json
.venv/bin/python -m study_sight.tools.edit_seats --source VIDEO --seats configs/seats/mycam.json

# run the monitor (writes runtime/status.json), then the dashboard in a second terminal (http://127.0.0.1:8000)
.venv/bin/python -m study_sight.monitor --source VIDEO --seats configs/seats/mycam.json \
    --model models/yolo26m.pt --imgsz 960 --every 3 --debounce 3 --realtime --loop
.venv/bin/python -m study_sight.dashboard --seats configs/seats/mycam.json

# same polygons over many still images
.venv/bin/python -m study_sight.tools.batch_images --seats SEATS.json --glob "external_data/.../*.jpg"
```

There is no test suite, linter or build step configured. Verify changes by running the monitor on a video or image (`--show` for a preview window, or a single image to print per-seat results).

## Architecture

Three decoupled stages that communicate only through JSON files:

1. **Seat config** (`configs/seats/*.json`): `{"seats": [{"id": "S1", "polygon": [[x,y],...]}]}`, one file per camera view. Pixel coordinates are tied to that camera's frame size, so polygons must be redrawn if the camera or resolution changes. `edit_seats` keeps the old file as `.bak`.
2. **Monitor** (`monitor.py` + `fixed_zones.py` + `core.py`): reads frames, runs YOLO (person class only, `core.PERSON = 0`), feeds the boxes to `SeatTracker.update(boxes, now)`, and writes `runtime/status.json` via `core.write_status`. The write is atomic (temp file + `os.replace`), so keep it that way because the dashboard reads concurrently. Status is rewritten on change or every 5s.
3. **Dashboard** (`dashboard/`): dependency-free `http.server`. It serves `index.html` plus `/api/seats` and `/api/status`, which are raw file reads of the two JSON files above. The page polls every 2s. It must never expose camera frames.

### Occupancy logic (`fixed_zones.SeatTracker`)

- Seat polygons are rasterised once into boolean masks. Person boxes are painted into one mask using only the lower 60% of each box (seated people overlap a seat with torso and legs).
- Seat "hit" = overlap fraction of the seat area ≥ `--min-overlap`.
- Becomes occupied after `--debounce` consecutive hits. Debounce counts processed frames, so with `--every N` it spans `N × debounce` raw frames.
- Becomes free only after `--release-seconds` without a hit.
- Time is `frame_idx / fps` for video files and wall-clock for live cameras.
- Single-image mode in `monitor.py` forces `debounce = 1`. `batch_images.py` does the same via `SeatTracker(..., 1)`.

`posture.py` keeps standing people out of the count before boxes reach the tracker. Two modes in `monitor.py` / `business/pitch_video.py`: `--pose-model` adds a `PoseGate` (the normal detector finds everyone, the pose model runs every `--pose-every` frames and only marks standing people; undetected-by-pose people count as seated, because a pose model alone misses people hidden behind desks), or a pose model as `--model` (only seated people count; undercounts). The standing rule is torso-relative knee/ankle geometry; tune its constants at the top of that file. `core.pick_device` picks CUDA / Apple GPU / CPU for `--device auto`.

`fixed_zones.py` is deliberately kept as the unchanged reference algorithm. The README plans adaptive variants as separate modules alongside it, not as edits to it.

### Other

- `business/` (about 2,600 lines) holds everything for marketing: the pitch/commercial video generators and per-client website-capture scripts (`captures/*_capture.py`), the video text (`commercial_text*.json`), brand and client screenshots in `assets/`, and the rendered videos in `pitches/<client>/`. It is not part of the monitoring path and needs `business/requirements.txt` (plus Google Chrome for `ariela_capture.py`).

## Privacy and git-ignored data

- Frames are saved only if `--out-video` / `--out-image` is passed. Keep it that way: the monitor must write status only by default.
- `models/`, `runtime/`, `external_data/`, `business/pitches/`, `business/assets/*` (except `logo/`), `*.mp4`, `*.pt` and `*.bak` are git-ignored. `external_data/` holds third-party footage that may show identifiable people and may be unlicensed, so don't share or commit it. Model weights are downloaded automatically by Ultralytics.
