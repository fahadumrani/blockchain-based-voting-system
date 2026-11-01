# Face Verification Demo (Standalone)

A small standalone demo of **one** check from the Blockchain Based Voting
System final-year project: at voter activation time, the voter's **live
photo** is compared against the photo stored in their **NADRA record**.

- Live photo matches the record photo → **✓ MATCH** (activation can proceed)
- No match → **✗ NO MATCH** (activation would be stopped)

It is completely separate from the voting system — no login, no election,
no connection to the voter/admin apps. Its only job is to demonstrate the
face check on its own.

## How to run

1. **One-time setup:** double-click `install.bat`
   This installs Flask and DeepFace (a few hundred MB in total, one
   time only). Face detection uses the modern **YuNet** detector (a
   one-time 233 KB model download on the first check) - the old
   built-in OpenCV Haar detector missed ordinary phone photos in
   testing. Uploaded photos are also **auto-straightened** first -
   phone photos are often stored sideways (EXIF orientation), which
   makes detectors see a sideways face.
   The first verification also downloads the ArcFace face model once
   (about 137 MB). After that, everything works **offline**.
2. **Every time:** double-click `start.bat`
3. Open **http://127.0.0.1:5002** in your browser.

> The webcam button only works on `http://127.0.0.1` / `localhost`
> addresses — browsers treat those as secure, so no HTTPS setup is needed.

## How to use

1. **NADRA Record Photo (A):** upload any portrait photo — this stands in
   for the photo stored in the citizen's NADRA record.
2. **Live Photo (B):** click *Start Camera*, look at the camera, click
   *Capture Photo* — or, if there is no camera, upload a photo file
   instead.
3. Click **Verify Face**.

The result page shows MATCH or NO MATCH plus the **measured distance**,
the **match threshold**, and the model name (**ArcFace**), so the working
can be explained in a viva: the model converts each face into a list of
numbers (an embedding); a small distance between the two lists means the
same person. Distance ≤ threshold → match.

## Honest limitations

- **The match threshold is calibrated, not the library default.**
  DeepFace's ArcFace default (0.68) wrongly matched two complete
  strangers in testing (distance 0.6503). Genuine pairs scored
  0.06-0.30 and stranger pairs 0.65+, so this demo decides at
  **0.50** (`MATCH_THRESHOLD` in `app.py`), with margin on both sides.

- **No liveness detection.** This is basic photo-to-photo verification.
  Holding a printed photo (or a phone screen showing a photo) of the
  person in front of the camera can fool it. A production system would
  add a liveness check (blink / turn-head challenges); that is out of
  scope for this demo.
- **Lighting and angle matter.** A dim room, a tilted face, or a very old
  record photo can cause a genuine person to be rejected. Good front
  light and looking straight at the camera give the best results.
- **It is a simulation of the NADRA side.** Real NADRA photos/APIs are
  restricted; here any uploaded photo plays the role of the record photo.

## Privacy

Both photos are processed **on this computer only**. They are saved to a
temporary `uploads/` folder just for the seconds the comparison takes and
are **deleted immediately after each verification**. Nothing is sent to
any server or cloud.
