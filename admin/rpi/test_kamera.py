#!/usr/bin/env python3
"""Test kamery (Camera Module 3) cez Picamera2, obraz otočený o 180° (kamera je v oku hore nohami)."""
import os
from libcamera import Transform
from picamera2 import Picamera2

out = os.path.expanduser("~/hlava/test/kamera_picamera2.jpg")
os.makedirs(os.path.dirname(out), exist_ok=True)
cam = Picamera2()
cfg = cam.create_still_configuration(main={"size": (2304, 1296)}, transform=Transform(hflip=1, vflip=1))
cam.configure(cfg)
cam.start()
cam.capture_file(out)
cam.stop()
print("uložené:", out)
