"""Regression test for the Admin live-camera preview (2026-11-03).

Bug found: admin_desktop._capture_face_photo built its preview with
``base64.b64encode`` but the module never imported ``base64`` at the
top level (only _cand_show_preview had a local import). Every preview
tick therefore raised NameError, the warning was swallowed by the
per-tick status clear, and the preview label stayed black - while
Capture Photo still worked, because state["frame"] is stored before
the failing display step. NADRA never had this bug: nadra_desktop.py
imports base64 at line 51.

This test runs the real preview loop against a fake camera that
returns a bright synthetic frame, then checks the preview label
actually shows non-black pixels at 480x360.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pytest
import tkinter as tk

import cv2

import admin_desktop as ad


class FakeCap:
    """Stand-in camera returning a bright, unmistakably coloured frame."""

    def __init__(self, *args, **kwargs):
        img = np.zeros((480, 640, 3), dtype=np.uint8)
        img[:, :320] = (180, 60, 30)    # BGR blue-ish half
        img[:, 320:] = (60, 220, 240)   # BGR bright half
        img[100:380, 200:440] = (40, 40, 200)  # red-ish block
        self._frame = img

    def isOpened(self):
        return True

    def read(self):
        return True, self._frame.copy()

    def release(self):
        pass


def test_admin_preview_shows_frame(monkeypatch):
    monkeypatch.setattr(cv2, "VideoCapture", FakeCap)
    root = tk.Tk()
    root.withdraw()
    seen = {}

    def inspect():
        for win in root.winfo_children():
            if isinstance(win, tk.Toplevel):
                for widget in win.winfo_children():
                    img = getattr(widget, "image", None)
                    if img is not None and str(widget.cget("image")):
                        seen["size"] = (img.width(), img.height())
                        seen["pixels"] = (
                            img.get(5, 5),
                            img.get(240, 180),
                            img.get(470, 350),
                        )

    def finish():
        for win in list(root.winfo_children()):
            if isinstance(win, tk.Toplevel):
                win.destroy()

    root.after(1200, inspect)
    root.after(2500, finish)
    root.after(6000, finish)  # safety net so the test can never hang
    ad._capture_face_photo(root)
    try:
        root.destroy()
    except Exception:
        pass

    assert seen.get("size") == (480, 360)
    pixels = seen.get("pixels", ())
    assert pixels, "preview label never received an image"
    # Every sampled pixel must be a real frame colour, not black.
    assert all(sum(px) > 30 for px in pixels), pixels
    # The three samples must differ: a real picture, not a flat fill.
    assert len(set(pixels)) >= 2, pixels


if __name__ == "__main__":
    # Standalone run (python tests/test_admin_preview.py, under
    # xvfb-run on headless machines): execute the same check pytest
    # runs, with a minimal stand-in for the monkeypatch fixture.
    class _MonkeyPatch:
        def setattr(self, obj, name, value):
            setattr(obj, name, value)

    test_admin_preview_shows_frame(_MonkeyPatch())
    print("Admin preview check passed (standalone run).")
