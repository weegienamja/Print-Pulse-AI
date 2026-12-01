"""Enroll a known printer from its panel or app and record attributed, offline evidence."""
import argparse
import math
import re
import time
from .adapters import private_host
from .network import mac_identity
from .normalize import Batch
from .storage import Store, data_root


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", required=True, type=private_host)
    p.add_argument("--mac", required=True)
    p.add_argument("--firmware")
    p.add_argument("--print-count", type=int)
    p.add_argument("--print-minutes", type=int)
    p.add_argument("--filament-grams", type=float)
    opts = p.parse_args()
    identity = mac_identity(opts.mac)
    if not identity or (opts.firmware and not re.fullmatch(r"v?[0-9.]{3,24}", opts.firmware)):
        p.error("Check MAC address and firmware version.")
    if any(x is not None and (x < 0 or not math.isfinite(x)) for x in (opts.print_count, opts.print_minutes, opts.filament_grams)):
        p.error("App counters must be non-negative.")
    s = Store(data_root() / "telemetry.sqlite3")
    try:
        device = s.register(identity, "Anycubic Kobra S1", "anycubic-lan", opts.host, 10, 30)
        batch = Batch("app.printer_info", {"evidence": "Operator-supplied Anycubic Printer Info", "timestamp_basis": "time entered"})
        for key, value, unit in (("app.firmware", opts.firmware, "version"), ("app.print_count", opts.print_count, "prints"),
                                 ("app.print_time", opts.print_minutes, "min"), ("app.filament_usage", opts.filament_grams, "g")):
            batch.put(key, value, unit, "reported")
        if batch.values:
            batch.raw["fields"] = {k:v[0] for k,v in batch.values.items()}
            s.append(device["id"], batch, time.time(), "anycubic-app-snapshot")
        print("Registered printer. Restart the monitor if it is already open.")
    finally:
        s.engine.dispose()

if __name__ == "__main__":
    main()
