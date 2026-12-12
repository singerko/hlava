"""Jedno zdieľané virtuálne zariadenie Hailo (VDevice) pre všetky modely v procese senses.

YOLO (cez picamera2.devices.Hailo) aj VLM bežia na tom istom VDevice s plánovačom
ROUND_ROBIN. Držíme si vlastnú referenciu, aby zatvorenie YOLO neuvoľnilo zariadenie VLM.
"""
from __future__ import annotations

import threading

_lock = threading.Lock()
_held = False


def vdevice():
    global _held
    from hailo_platform import HailoSchedulingAlgorithm, VDevice  # type: ignore
    from picamera2.devices.hailo.hailo import Hailo  # type: ignore

    with _lock:
        if Hailo.TARGET is None:
            p = VDevice.create_params()
            p.scheduling_algorithm = HailoSchedulingAlgorithm.ROUND_ROBIN
            p.group_id = "SHARED"
            Hailo.TARGET = VDevice(p)
        if not _held:
            Hailo.TARGET_REF_COUNT += 1
            _held = True
        return Hailo.TARGET
