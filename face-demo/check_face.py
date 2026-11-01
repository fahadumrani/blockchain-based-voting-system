"""Face demo ki machine check - asal error pakarne ke liye.

Chalane ka tareeqa: is file ko face-demo folder me rakhein, phir
command prompt / terminal me likhein:   python check_face.py
Jo output aye, woh POORA copy karke bhej dein - asal wajah usi me
likhi hogi.
"""
import base64
import os
import sys
import tempfile
import traceback

print("=" * 60)
print("FACE DEMO - MACHINE CHECK")
print("=" * 60)

# ---- 1) Versions ---------------------------------------------------
print("\n[1] Versions")
print("Python:", sys.version.split()[0])
try:
    import deepface
    print("DeepFace:", getattr(deepface, "__version__", "?"))
except Exception:
    print("DeepFace import FAIL:")
    traceback.print_exc()
    sys.exit(1)
try:
    import cv2
    print("OpenCV:", cv2.__version__)
except Exception:
    print("OpenCV import FAIL:")
    traceback.print_exc()

# ---- 2) Model files (weights) ki haalat ----------------------------
print("\n[2] Model files (~/.deepface/weights) - sahi size ke sath")
EXPECTED = {
    "face_detection_yunet_2023mar.onnx": 232589,
    "haarcascade_frontalface_default.xml": 930127,
    "haarcascade_eye.xml": 341406,
    "arcface_weights.onnx": 136588094,
    "facenet_weights.onnx": 91197798,
}
weights_dir = os.path.join(os.path.expanduser("~"), ".deepface", "weights")
print("Folder:", weights_dir)
if not os.path.isdir(weights_dir):
    print("  !! Ye folder mojood hi nahi - koi model download nahi hua")
else:
    for name, want in EXPECTED.items():
        path = os.path.join(weights_dir, name)
        if not os.path.exists(path):
            print(f"  {name}: MAJOOD NAHI (download nahi hua)")
        else:
            got = os.path.getsize(path)
            mark = "OK" if got == want else "!! SIZE GHALAT (download adhoora/corrupt)"
            print(f"  {name}: {got} bytes (sahi: {want}) {mark}")

# ---- 3) Test photo par chehra dhoondna ------------------------------
TEST_JPEG_B64 = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAoHBwgHBgoICAgLCgoLDhgQDg0NDh0VFhEYIx8lJCIf"
    "IiEmKzcvJik0KSEiMEExNDk7Pj4+JS5ESUM8SDc9Pjv/2wBDAQoLCw4NDhwQEBw7KCIoOzs7Ozs7"
    "Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozv/wAARCAEAAQADASIA"
    "AhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQA"
    "AAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3"
    "ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWm"
    "p6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEA"
    "AwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSEx"
    "BhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElK"
    "U1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3"
    "uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD1Wiii"
    "gApMClooASloooAKMUtFACUUUUAFFFFABRSZwcZqtcapYWilri9giAOPmkAoAtUVyWofEvw5YSvF"
    "9ped1/54oWB/HpWT/wALfsA3/IMnZfUOAT+B6UAeh0tcNB8WdCdkEsF1GG+8dgO38jzWjbfETwzc"
    "yBBfFGI43oQPzoA6el4qnaatp1+P9FvYZj1wjgn8qsgjPJoAfRSZooAWiiigBCKOKKKACiikoAMU"
    "tFFABRSUUALRRRQAUUUUAFFFLQAUUUUAJRRUc0yQRNI5AVRkk0ASVyXif4g6b4ddrYo1xdbchI2B"
    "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"
    "AA0gP//Z"
)
tmp = os.path.join(tempfile.gettempdir(), "check_face_test.jpg")
with open(tmp, "wb") as fh:
    fh.write(base64.b64decode(TEST_JPEG_B64))

from deepface import DeepFace

print("\n[3] Chehra dhoondna (test photo - is me chehra hai)")
for backend in ("yunet", "opencv"):
    try:
        faces = DeepFace.extract_faces(
            tmp, detector_backend=backend, enforce_detection=True)
        print(f"  {backend}: OK - chehra mila (confidence "
              f"{faces[0]['confidence']:.2f})")
    except Exception:
        print(f"  {backend}: FAIL - asal error:")
        traceback.print_exc()

# ---- 4) Pehchan (ArcFace) ka test -----------------------------------
print("\n[4] Pehchan wala hissa (ArcFace) - pehli dafa 137 MB model")
print("    download ho sakta hai, thora waqt lag sakta hai...")
try:
    r = DeepFace.verify(tmp, tmp, model_name="ArcFace",
                        detector_backend="yunet", enforce_detection=True)
    print(f"  ArcFace: OK - verified={r['verified']} "
          f"distance={r['distance']:.4f}")
except Exception:
    print("  ArcFace: FAIL - asal error:")
    traceback.print_exc()

print("\n" + "=" * 60)
print("CHECK KHATAM - upar wala POORA output copy karke bhej dein")
print("=" * 60)
