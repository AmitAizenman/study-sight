# Study Sight

Shows which seats in a study area are free or taken, in real time, from an ordinary fixed camera.
YOLO finds the people; each seat is a polygon; a seat is occupied when a person overlaps it.
A small web dashboard shows the result. Only seat status is stored, never images.

## Layout

```
study_sight/
  core.py            shared constants and the status-file writer
  fixed_zones.py     occupancy with fixed seat polygons (the original algorithm, kept as the reference)
  posture.py         standing vs seated from a pose model's keypoints (standing people are not counted)
  monitor.py         run it on a video file, image or camera
  tools/             draw_seats, edit_seats, batch_images
  dashboard/         tiny web server + page that shows the live status
configs/seats/       seat polygon files (one per camera view)
business/            everything for marketing, outside the package (extra requirements, see below)
  commercial*.py, pitch_video.py   pitch / commercial video generators
  captures/*_capture.py            per-client website mock-up screenshot scripts
  commercial_text*.json            video text (he / en)
  assets/                          brand logo (tracked) + client screenshots (git-ignored)
  pitches/                         rendered videos per client (git-ignored)
models/  runtime/  external_data/  business/pitches/  business/assets/<client>/     local only, git-ignored
```

## Setup

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

## Everyday use (run from the project root)

```bash
# 1. draw one polygon per seat on a frame of your video (or fix existing ones)
.venv/bin/python -m study_sight.tools.draw_seats --source VIDEO --out configs/seats/mycam.json
.venv/bin/python -m study_sight.tools.edit_seats --source VIDEO --seats configs/seats/mycam.json

# 2. run the monitor (writes runtime/status.json)
.venv/bin/python -m study_sight.monitor --source VIDEO --seats configs/seats/mycam.json \
    --model models/yolo26m.pt --imgsz 960 --every 3 --debounce 3 --realtime --loop

# 3. open the dashboard in a second terminal, then visit http://127.0.0.1:8000
.venv/bin/python -m study_sight.dashboard --seats configs/seats/mycam.json
```

Only count seated people: add a YOLO **pose** model next to the normal detector (it downloads automatically):

```bash
.venv/bin/python -m study_sight.monitor --source VIDEO --seats configs/seats/mycam.json --model models/yolo26m.pt --imgsz 960 \
    --pose-model models/yolo26m-pose.pt --every 6 --debounce 2
```
The detector finds every person (also people half hidden behind a desk, which a pose model alone misses); a person is
dropped only when the pose model sees them standing. Standing people are drawn as grey boxes. The pose model is the
expensive part, so it runs every `--pose-every 3` processed frames. On an Apple-silicon Mac this costs about 55 ms per
processed frame (about 145 ms on CPU only); `--device auto` (default) picks CUDA, then the Apple GPU, then CPU.
Using a pose model as `--model` also works but undercounts partly hidden people.

Useful monitor options: `--show` (preview window), `--out-video FILE` (stores images, keep it local),
`--out-scale 0.5` (draw the saved video / preview at half size: much faster for 4K), `--every N` (run the model every Nth frame),
`--release-seconds 5` (seconds without a person before a seat turns free), `--conf`, `--min-overlap`.

## Business / marketing videos

```bash
.venv/bin/pip install -r business/requirements.txt

# plain commercial
.venv/bin/python -m business.commercial --source VIDEO --seats configs/seats/mycam.json \
    --out business/pitches/myclient/commercial.mp4 --copy business/commercial_text.json

# commercial with a "live seats" page inside a client's own website (Chrome needed for the capture step)
.venv/bin/python -m business.captures.mta_capture --seats configs/seats/classroom.json --out business/assets/mta
.venv/bin/python -m business.commercial --source VIDEO --seats configs/seats/classroom.json --lang he \
    --site-assets business/assets/mta --out business/pitches/mta/commercial-mta-he.mp4
```

Each `business/captures/*_capture.py` builds the screenshots for one client site (`ariela`, `mazeh9`, `cenlib`, `yadlabanim`, `afeka`,
`smkb`, `mta`) into `business/assets/<client>/`. Add `--no-blur` to `commercial` only for footage you may show.
`commercial_text_mazeh9.json` is an alternative copy deck (`--copy`).

**Current pitch version (v2, `*-he-noblur-v2.mp4` in `business/pitches/<client>/`)** uses the 4K library clip
`external_data/14829633_3840_2160_30fps.mp4` with `configs/seats/cam3.json` (65 seats) and the detector + pose gate, so only
seated people count. Rebuild it with:

```bash
CACHE=runtime/cam3_dash_noblur_he.pkl   # first use builds it (~4 min), later renders reuse it
.venv/bin/python -m business.captures.mta_capture --seats configs/seats/cam3.json --out business/assets/mta --cache $CACHE --states 50,47
.venv/bin/python -m business.commercial --source external_data/14829633_3840_2160_30fps.mp4 --seats configs/seats/cam3.json \
    --lang he --no-blur --model models/yolo26m.pt --pose-model models/yolo26m-pose.pt --copy business/commercial_text.json \
    --site-assets business/assets/mta --cache $CACHE --out business/pitches/mta/commercial-mta-he-noblur-v2.mp4
```
`--states 50,47` are free-seat counts that occur in that clip (the old classroom clip used `23,21`). The older
classroom versions (`*-he-noblur.mp4`) are kept next to the v2 files. `ariela_capture` takes the cache via the
`STATES_PKL` environment variable instead of `--cache`.

**Current template (v5)**: the commercial runs camera + features, the client's website with a new "זמינות מושבים" menu item,
a plain-words privacy slide (add `--no-privacy` to drop it), the product dashboards, then the end card. Name outputs
`business/pitches/<institution>/<institution>-Study-Sight.mp4`. New captures are `colman`, `hit`, `shenkar` and `biu`
(`biu_capture` is built from your own screenshot `business/assets/biu/home.png`, because that site blocks automated browsers).
The recipe for a new institution is in `.claude/skills/pitch-video/SKILL.md`.

## Privacy and data

- The monitor writes only per-seat status. Images are saved only if you pass `--out-video` / `--out-image`.
- Videos and images under `external_data/` come from third parties, may show identifiable people, and may be
  unlicensed. They are git-ignored. Do not share them, and use your own consented footage for anything public.

## Planned

An adaptive variant (seat zones that follow small chair or camera movement) will live in separate modules next
to `fixed_zones.py`, so the fixed-zone algorithm stays available as the baseline.
