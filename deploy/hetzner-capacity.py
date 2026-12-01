#!/usr/bin/python3
"""Fixed read-only SSH command for the PrintPulse capacity reader."""
import json
import os
import time
from pathlib import Path

directory = Path("/var/lib/printpulse/incoming")
fs = os.statvfs(directory)
reserve = directory / ".migration-reserve"
try:
    held = reserve.stat().st_blocks * 512
except FileNotFoundError:
    held = 0
print(json.dumps({
    "checked": int(time.time()),
    "total": fs.f_blocks * fs.f_frsize,
    "used": (fs.f_blocks - fs.f_bfree) * fs.f_frsize,
    "available": fs.f_bavail * fs.f_frsize,
    "reserve": held,
}))
