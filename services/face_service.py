"""Face verification for website login (CNIC + face, no password).

Compares the voter's LIVE photo against the photo stored in their
NADRA record, using the engine proven in the standalone face-demo
(face-demo/): DeepFace with the ArcFace model, YuNet (then OpenCV)
face detection, and a match threshold calibrated in testing (0.50 -
DeepFace's ArcFace default of 0.68 wrongly matched complete strangers
at 0.6503, while genuine same-person pairs scored 0.06-0.30).

DeepFace is imported LAZILY: the website and the test suite run fine
without it installed; only an actual face check needs it. The live
photo is written to a temp file for the check and ALWAYS deleted
afterwards - it is never stored anywhere. The NADRA record photo is
only read: verification runs on a normalized temp copy and the
original file is never modified.
"""
import os
import sys
import tempfile

MODEL_NAME = "ArcFace"
DETECTOR_BACKENDS = ("yunet", "opencv")
MATCH_THRESHOLD = 0.50


def _normalize_photo(path):
    """EXIF-straighten + standardize a photo in place (temp copies only).

    Same logic as the face-demo: phone photos are often stored sideways
    with an EXIF orientation tag that face detectors cannot read, so
    the tag is applied to the pixels first; the copy is also converted
    to RGB and capped at 1600 px. No-op if Pillow is unavailable or the
    file is not a readable image.
    """
    try:
        from PIL import Image, ImageOps

        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((1600, 1600))
            img.save(path, "JPEG", quality=92)
    except Exception:
        pass


def _detect_face(deepface, path):
    """First detector backend that finds a face in path, or None."""
    for backend in DETECTOR_BACKENDS:
        try:
            faces = deepface.extract_faces(
                path, detector_backend=backend, enforce_detection=True)
            if faces:
                return backend
        except Exception:
            continue
    return None


def _count_faces(deepface, path):
    """How many faces the first working detector finds in path
    (0 when no detector finds any)."""
    for backend in DETECTOR_BACKENDS:
        try:
            faces = deepface.extract_faces(
                path, detector_backend=backend, enforce_detection=True)
            return len(faces)
        except Exception:
            continue
    return 0


# A live photo whose average brightness is below this is reported as
# too_dark (the real reason) instead of a vague "no face". Measured
# calibration 2026-10-31: normal room photos score 179-192, a
# near-black frame scores ~8 - the threshold sits far from both.
DARK_THRESHOLD = 40.0


def _brightness(image_bytes):
    """Average grayscale brightness (0-255) of an image, or None
    when it cannot be measured here (no Pillow and no OpenCV)."""
    try:
        import io
        from PIL import Image, ImageStat
        with Image.open(io.BytesIO(image_bytes)) as img:
            return float(ImageStat.Stat(img.convert("L")).mean[0])
    except Exception:
        pass
    try:
        import cv2
        import numpy as np
        frame = cv2.imdecode(
            np.frombuffer(image_bytes, dtype=np.uint8),
            cv2.IMREAD_GRAYSCALE)
        if frame is not None:
            return float(frame.mean())
    except Exception:
        pass
    return None


def verify_against_nadra_photo(nadra_photo_path, live_image_bytes):
    """Verify a voter's live photo against their NADRA record photo.

    Returns (ok, detail). detail is a short machine-readable string:
      "match:distance=0.1234"   - same person; login may proceed
      "no_match:distance=0.98"  - a different person
      "multiple_faces:live"     - MORE THAN ONE face in the live photo
      "no_face:live"            - no face detected in the live photo
      "no_face:nadra"           - no face detected in the NADRA photo
      "no_face:unknown"         - detection passed, verify still failed
      "not_configured:..."      - DeepFace is not installed here
      "no_photo:..."            - the record photo file itself is gone
      "too_dark:brightness=N"   - the live photo is too dark to judge
      "no_live_photo"           - the caller supplied no live image
      "error:..."               - anything else went wrong
    """
    if not live_image_bytes:
        return False, "no_live_photo"
    if not nadra_photo_path or not os.path.isfile(nadra_photo_path):
        return False, "no_photo:nadra photo file is missing"
    try:
        from deepface import DeepFace
    except ImportError:
        return False, ("not_configured: deepface is not installed for "
                       f"this Python: {sys.executable}")

    bright = _brightness(live_image_bytes)
    if bright is not None and bright < DARK_THRESHOLD:
        return False, f"too_dark:brightness={bright:.0f}"

    live_path = nadra_copy = None
    try:
        fd, live_path = tempfile.mkstemp(suffix=".jpg", prefix="live_")
        with os.fdopen(fd, "wb") as fh:
            fh.write(live_image_bytes)
        fd, nadra_copy = tempfile.mkstemp(suffix=".jpg", prefix="nadra_")
        with os.fdopen(fd, "wb") as out, \
                open(nadra_photo_path, "rb") as src:
            out.write(src.read())
        _normalize_photo(live_path)
        _normalize_photo(nadra_copy)

        if _detect_face(DeepFace, live_path) is None:
            return False, "no_face:live"
        if _count_faces(DeepFace, live_path) > 1:
            # A login photo must show exactly ONE person (audit fix):
            # with two faces present the match could belong to either.
            return False, "multiple_faces:live"
        if _detect_face(DeepFace, nadra_copy) is None:
            return False, "no_face:nadra"

        no_face_error = None
        last_error = None
        for backend in DETECTOR_BACKENDS:
            try:
                result = DeepFace.verify(
                    img1_path=nadra_copy,
                    img2_path=live_path,
                    model_name=MODEL_NAME,
                    detector_backend=backend,
                    enforce_detection=True,
                )
            except ValueError as exc:
                # This detector found no face - try the next one.
                no_face_error = exc
                continue
            except Exception as exc:  # backend unavailable - try next
                last_error = exc
                continue
            distance = float(result["distance"])
            ok = distance <= MATCH_THRESHOLD
            kind = "match" if ok else "no_match"
            return ok, f"{kind}:distance={distance:.4f}"
        if no_face_error is not None:
            return False, "no_face:unknown"
        if last_error is not None:
            return False, f"error:{last_error.__class__.__name__}"
        return False, "error:no detector backend available"
    except Exception as exc:  # a face check must never crash the login
        return False, f"error:{exc.__class__.__name__}"
    finally:
        for path in (live_path, nadra_copy):
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass

