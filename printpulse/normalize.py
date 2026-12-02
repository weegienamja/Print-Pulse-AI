"""Only fields carried by this individual report get a new receive timestamp."""
import math
import re
from dataclasses import dataclass, field
from pathlib import PureWindowsPath
from anycubic_lan.reports import (FanReport, InfoReport, MultiColorBoxReport,
                                  PrintReport, TemperatureReport, parse_message)

BASE_UNITS = {
    "nozzle": "°C", "nozzle_target": "°C", "bed": "°C", "bed_target": "°C",
    "chamber": "°C", "chamber_target": "°C", "fan_speed_pct": "%",
    "aux_fan_speed_pct": "%", "box_fan_level": "level", "firmware": "version",
    "state": "state", "camera_advertised": "boolean", "job.filename": "name",
    "job.progress": "%", "job.current_layer": "layer", "job.total_layers": "layer",
    "job.print_time": "min", "job.remain_time": "min", "job.status": "state",
    "job.task": "id", "ace.count": "boxes", "response_code": "code",
}
THERMAL = ("nozzle", "nozzle_target", "bed", "bed_target", "chamber", "chamber_target")
FANS = ("fan_speed_pct", "aux_fan_speed_pct", "box_fan_level")
JOB = ("filename", "progress", "current_layer", "total_layers", "print_time", "remain_time")

def safe_label(value):
    if not isinstance(value, str):
        return value
    if re.search(r"(?:https?://|rtsp://|bearer\s|[?&](?:s|token)=)", value, re.I):
        return None
    return "".join(c for c in value if c.isprintable())[:160]

@dataclass
class Batch:
    kind: str
    raw: dict
    values: dict = field(default_factory=dict)
    reset: set = field(default_factory=set)

    def put(self, name, value, unit=None, quality="observed"):
        if value is None or (isinstance(value, float) and not math.isfinite(value)):
            return
        value = safe_label(value)
        if value is not None:
            self.values[name] = (value, unit or BASE_UNITS[name], quality)

def normalise(packet: dict) -> Batch | None:
    report = parse_message(packet)
    if not isinstance(report, (InfoReport, TemperatureReport, FanReport, MultiColorBoxReport, PrintReport)):
        return None
    env = report.envelope
    action = env.action if env.action in {"query", "getInfo", "start", "update", "pause", "resume", "stop", "autoUpdateInfo", "autoUpdateDryStatus"} else None
    batch = Batch(report.kind, {"type": report.kind, "action": action, "code": env.code})
    raw_data = packet.get("data")
    if isinstance(raw_data, dict):
        # Literal wire values for selected scalar evidence. Never keep arbitrary nested objects.
        evidence = {}
        for key in ("curr_nozzle_temp", "target_nozzle_temp", "curr_hotbed_temp", "target_hotbed_temp",
                    "curr_chamber_temp", "fan_speed_pct", "curr_layer", "total_layers", "progress"):
            v = raw_data.get(key)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                evidence[key] = v
        batch.raw["data"] = evidence
    if isinstance(report, PrintReport) and packet.get("state") in ("paused","pausing","stopped","stoped") and isinstance(env.code,int) and env.code!=200:
        reason = {10401:"Paused by user",10601:"Stopped by user",11518:"Filament is stuck",11801:"Printer detected spaghetti"}.get(env.code, f"Printer reason {env.code}")
        batch.put("job.pause_reason",reason,"reason")
        batch.put("job.status","paused" if packet["state"] in ("paused","pausing") else "stopped")
    if env.is_error:
        batch.put("response_code", env.code)
        if isinstance(report, PrintReport) and "job.pause_reason" not in batch.values:
            batch.put("job.error",f"Printer reported print error {env.code}","reason")
        return batch
    if isinstance(report, (InfoReport, TemperatureReport)) and report.temperatures:
        for key in THERMAL:
            batch.put(key, getattr(report.temperatures, key))
    if isinstance(report, (InfoReport, FanReport)):
        for key in FANS:
            batch.put(key, getattr(report.fans, key))
    job = None
    if isinstance(report, InfoReport):
        batch.put("firmware", report.firmware_version)
        batch.put("state", report.printer_state)
        if report.camera_url:
            batch.put("camera_advertised", True)
        job = report.project
        if isinstance(raw_data, dict) and "project" in raw_data and raw_data["project"] is None:
            batch.reset.add("job.")
            batch.put("job.status", "no active job")
    if isinstance(report, PrintReport) and not report.command_failed:
        job = report.job
        batch.put("job.status", report.job_state)
    if job is not None:
        for key in JOB:
            value = getattr(job, key)
            if key == "filename" and value:
                value = PureWindowsPath(value).name
            batch.put("job." + key, value)
        batch.put("job.task", job.task_id)
        if job.pause:
            batch.put("job.status", "paused")
        elif job.print_status is not None and "job.status" not in batch.values:
            batch.put("job.status", job.print_status.name.lower())
    if isinstance(report, MultiColorBoxReport) and report.boxes is not None:
        if report.is_full_list:
            batch.reset.add("ace.")
            batch.put("ace.count", len(report.boxes))
        for box in report.boxes:
            if box.id is None:
                continue
            prefix = f"ace.{box.id}."
            for key, value, unit in (("model", box.model_id, "id"), ("temperature", box.temp, "°C"),
                                     ("humidity", box.humidity, "% RH"), ("loaded_slot", box.loaded_slot_raw, "slot"),
                                     ("feed_status", box.feed_status, "state")):
                quality = "ambiguous" if key == "humidity" and value == 0 else "observed"
                batch.put(prefix + key, value, unit, quality)
            if box.drying:
                batch.put(prefix + "drying_status", box.drying.status, "state")
                batch.put(prefix + "drying_target", box.drying.target_temp, "°C")
                batch.put(prefix + "drying_humidity", box.drying.humidity, "% RH",
                          "ambiguous" if box.drying.humidity == 0 else "observed")
            for slot in box.slots:
                if slot.index is None:
                    continue
                slot_key = prefix + f"slot.{slot.index}."
                batch.put(slot_key + "material", slot.material, "material")
                batch.put(slot_key + "status", slot.status, "state")
                if slot.color and all(0 <= n <= 255 for n in slot.color):
                    batch.put(slot_key + "colour", "#%02x%02x%02x" % slot.color, "RGB")
    return batch
