---
name: pitch-video
description: Use when making a Study Sight pitch video for a new institution (library or university), or re-rendering an existing one. Covers the capture script per client, the render command, the output name, and the checks to run before showing it.
---

# Pitch video for a new institution

The video is a Hebrew, no-blur commercial built by `business/commercial.py`. Scene order (the approved v5 template):
intro, camera view with features, the client's own website with a new "זמינות מושבים" menu item, a plain-words privacy slide, product dashboards, end card.
Run everything from the project root with `.venv/bin/python -m ...`.

## Output name

`business/pitches/<institution>/<institution>-Study-Sight.mp4`, for example `business/pitches/biu/biu-Study-Sight.mp4`.
Use the short lowercase institution name as the folder and file prefix. Keep older versions; never overwrite an approved file without asking.
The privacy slide stays on (never pass `--no-privacy`). Keep its wording simple: the audience is non-technical.

## Where files go

- **Capture scripts:** always `business/captures/<client>_capture.py` (never directly in `business/`). Run them as `python -m business.captures.<client>_capture`. New ones copy the closest script in that folder.
- **Screenshots and meta:** `business/assets/<client>/` (git-ignored).
- **Videos:** `business/pitches/<client>/<client>-Study-Sight.mp4` (git-ignored).

## Steps

1. **Probe the client page** with Playwright (`channel="chrome"`, 1920x1080). Look for: where a menu item can be added (top bar, side menu, tab row), the fonts and brand colors, the h1, the breadcrumb, and floating widgets (cookie bar, chat bubble, accessibility button, WhatsApp).
2. **Write `business/captures/<client>_capture.py`** by copying the closest existing one: `colman_capture.py` (top menu bar), `shenkar_capture.py` (side menu), `hit_capture.py` (tab row), `mta_capture.py` / `smkb_capture.py` (side menu), `biu_capture.py` (built from your own screenshot). It saves screenshots and `meta_he.json` into `business/assets/<client>/`.
3. **Capture** with the cached dashboard states (49 and 46 free seats occur in the library clip):
   ```bash
   .venv/bin/python -m business.captures.<client>_capture --seats configs/seats/cam3.json --out business/assets/<client> \
       --cache runtime/cam3_gate_dash_noblur_he.pkl --states 49,46 --langs he
   ```
4. **Render:**
   ```bash
   .venv/bin/python -m business.commercial --source external_data/14829633_3840_2160_30fps.mp4 --seats configs/seats/cam3.json \
       --lang he --no-blur --model models/yolo26m.pt --pose-model models/yolo26m-pose.pt --copy business/commercial_text.json \
       --site-assets business/assets/<client> --cache runtime/cam3_gate_dash_noblur_he.pkl \
       --out business/pitches/<client>/<client>-Study-Sight.mp4
   ```
   The cache already exists; without it the first render takes about 4 minutes.
5. **Check stills before showing it.** Read frames with OpenCV (there is no ffmpeg binary): `--stills 24,27,30` writes PNGs, or seek with `cv2.VideoCapture`. Look at: the highlight ring around the new menu item (site scene starts about 15.3 s), the live view, the privacy slide, the dashboards scene, and the end card. Delete stray stills afterwards.

## Gotchas

- **Layout shifts between screenshots.** Pages with animated hero sliders move after load, so the menu item rect drifts from the screenshot. Shrink the hero in every capture and move the mouse to a harmless spot (not over the hero) before each shot. Wait for fonts.
- **Ring color.** `ACCENT_BGR` in the capture script is the ring color. It must contrast with the menu bar (a blue ring on a blue bar is invisible). It is also stored in `meta_he.json`.
- **Caption overlap.** `caption_band` in the meta moves the caption. Raise it when the site content under the caption is dense.
- **Floating widgets** (cookie bar, chat, accessibility, WhatsApp) must be hidden by CSS or a small script so they do not show in the screenshots.
- **Bot-protected sites** (for example `lib.biu.ac.il`, Radware CAPTCHA): do not try to get around it. Ask the user for their own full-width screenshot saved to `business/assets/<client>/home.png` and build the mock-up from it, as `biu_capture.py` does.
- **`networkidle` never fires** on some sites. Use `domcontentloaded` plus a fixed wait.
- **Privacy slide claims.** Say only what is true: processing stays on a local computer, no video leaves the site, only free/taken seat status is stored and sent to the website, similar solutions are used worldwide. The source footnote cites Sensors (MDPI) 2020, 20(13), 3716; the paper itself could not be read (403), so do not add claims about its content.
- The result is a concept mock-up, not the client's live site. The assets in `business/assets/*` and the videos in `business/pitches/*` are git-ignored.
