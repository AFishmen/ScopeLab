import csv
import json
import os
import sqlite3
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

import numpy as np

from .plotdata import peak_indices


def _atomic(path, writer):
    temporary = path.with_name(f".{path.stem}.{uuid4().hex}{path.suffix}")
    try:
        writer(temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def database(root):
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "measurements.sqlite3", timeout=10)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS events (
            id TEXT PRIMARY KEY, timestamp TEXT NOT NULL, model TEXT NOT NULL,
            alarm INTEGER NOT NULL, payload TEXT NOT NULL
        )""")
        db.execute("CREATE INDEX IF NOT EXISTS event_time ON events(timestamp)")
    except Exception:
        db.close()
        raise
    return db


def save_event(event, run, manual=False):
    folder = run.root / event.timestamp[:10] / event.key
    folder.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": event.key, "timestamp": event.timestamp, "instrument": asdict(event.identity),
        "trigger": asdict(run.trigger), "window_mode": run.window, "acquisition_mode": event.acquisition_mode,
        "completion": event.completion,
        "measurements": {str(ch): asdict(cfg) for ch, cfg in run.channels.items()},
        "results": event.results, "alarms": event.alarms, "capture_ms": event.capture_ms,
        "compute_ms": event.compute_ms, "dead_ms": event.dead_ms, "warnings": list(event.warnings),
        "channels": {str(ch): wave.metadata for ch, wave in event.waves.items()},
    }
    errors = []
    fmt = run.waveform_format
    if fmt == "none" and (event.alarms or manual):
        fmt = "npz"
    operations = {}
    if fmt in ("csv", "both"):
        operations["波形 CSV"] = lambda: write_wave_csv(folder, event)
    if fmt in ("npz", "both"):
        def write_npz(path):
            arrays = {}
            for ch, wave in event.waves.items():
                arrays[f"ch{ch}_time_s"] = wave.time
                arrays[f"ch{ch}_voltage_v"] = wave.voltage
            np.savez_compressed(path, **arrays)
        operations["波形 NPZ"] = lambda: _atomic(folder / "waveforms.npz", write_npz)
    if event.screen is not None:
        operations["仪器截图"] = lambda: _atomic(folder / "scope.png", lambda p: p.write_bytes(event.screen))
    if run.plot or event.alarms or manual:
        operations["波形图"] = lambda: _atomic(folder / "plot.png", lambda p: render_plot(p, event))
    for label, operation in operations.items():
        try:
            operation()
        except Exception as exc:
            errors.append(f"{label}保存失败：{exc}")
    payload["warnings"].extend(errors)
    # Record the portable sidecar before indexing the measurement.
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    _atomic(folder / "measurement.json", lambda p: p.write_text(encoded, encoding="utf-8"))
    from contextlib import closing
    with closing(database(run.root)) as db, db:
        db.execute("INSERT OR REPLACE INTO events VALUES (?,?,?,?,?)",
                   (event.key, event.timestamp, event.identity.model, int(bool(event.alarms)), encoded))
    return errors


def write_wave_csv(folder, event):
    for ch, wave in event.waves.items():
        def writer(path):
            # Block writes avoid constructing a full additional N×2 array.
            with path.open("w", encoding="utf-8", newline="") as stream:
                stream.write("time_s,voltage_v\n")
                for start in range(0, wave.time.size, 100_000):
                    end = start + 100_000
                    data = np.column_stack((wave.time[start:end], wave.voltage[start:end]))
                    np.savetxt(stream, data, delimiter=",", fmt="%.17g")
        _atomic(folder / f"CH{ch}.csv", writer)


COLORS = {1: "#c48a00", 2: "#1387cb", 3: "#ba43ad", 4: "#269260"}


def render_plot(path, event):
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    figure = Figure(figsize=(11, 6), dpi=125, layout="constrained")
    FigureCanvasAgg(figure)
    axes = figure.subplots()
    for ch, wave in event.waves.items():
        indices = peak_indices(wave.voltage, 10000)
        axes.plot(wave.time[indices] * 1e6, wave.voltage[indices], color=COLORS[ch], label=f"CH{ch}")
        result = event.results.get(ch, {})
        if "start_s" in result:
            axes.axvspan(result["start_s"] * 1e6, result["end_s"] * 1e6, color=COLORS[ch], alpha=0.13)
    axes.set(xlabel="Time from trigger (µs)", ylabel="Scope voltage (V)",
             title=f"{event.identity.model}   {event.key}")
    axes.legend(loc="upper right")
    axes.grid(alpha=0.2)
    figure.savefig(path)


def query_events(root, start, end, alarm_only=False, limit=1000):
    from contextlib import closing
    with closing(database(root)) as db:
        cursor = db.execute("""SELECT payload FROM events
            WHERE timestamp >= ? AND timestamp < ? AND alarm >= ?
            ORDER BY timestamp DESC LIMIT ?""", (start, end, int(alarm_only), limit))
        return [json.loads(row[0]) for row in cursor]


def iter_results(events):
    for event in events:
        for channel, result in event["results"].items():
            yield event, channel, result


def export_history(path, events):
    headings = ["timestamp", "id", "model", "serial", "channel", "mode", "start_s", "end_s",
                "area", "area_unit", "peak", "pp", "rms", "unit", "baseline_v", "alarm", "error"]
    with Path(path).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, headings)
        writer.writeheader()
        for event, channel, result in iter_results(events):
            row = {key: result[key] for key in headings if key in result}
            row.update(timestamp=event["timestamp"], id=event["id"], model=event["instrument"]["model"],
                       serial=event["instrument"]["serial"], channel=f"CH{channel}")
            writer.writerow(row)
