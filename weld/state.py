"""State and history: the written record a machine keeps of itself.

State is written atomically (a temporary file, then a rename), so a
reader never meets a half-written record and a stopped run never
corrupts the last good one. History keeps a compact line per run in
a rolling three-day window.
"""

import json
import os
import time

from . import SCHEMA

HISTORY_WINDOW_S = 3 * 24 * 3600


def home_dir():
    return os.environ.get("WELD_HOME") or os.path.expanduser("~/weld")


def atomic_write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def write_state(home, sensed):
    state = {"schema": SCHEMA, "ts": sensed["ts"], "sense": sensed}
    atomic_write(os.path.join(home, "state.json"),
                 json.dumps(state, indent=1, sort_keys=True))
    return state


def read_state(home):
    try:
        with open(os.path.join(home, "state.json")) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _compact(sensed):
    storage = sensed.get("storage") or {}
    mem = sensed.get("memory") or {}
    load = sensed.get("load") or {}
    cores = load.get("cores") or 1
    busy = None
    if load.get("load1") is not None:
        busy = round(100.0 * load["load1"] / cores, 1)
    return {"ts": sensed["ts"], "busy_pct": busy,
            "mem_used_pct": mem.get("used_pct"),
            "free": {m: v["free_bytes"] for m, v in storage.items()}}


def append_history(home, sensed):
    path = os.path.join(home, "history.jsonl")
    rows = []
    if os.path.exists(path):
        with open(path, errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        pass
    rows.append(_compact(sensed))
    now = time.time()
    kept = []
    for row in rows:
        try:
            ts = time.mktime(time.strptime(row["ts"], "%Y-%m-%dT%H:%M:%SZ"))
            ts -= time.timezone  # stored as UTC
        except (ValueError, KeyError, OverflowError):
            continue
        if now - ts <= HISTORY_WINDOW_S:
            kept.append(row)
    atomic_write(path, "".join(json.dumps(r, sort_keys=True) + "\n"
                               for r in kept))
    return kept


def read_history(home):
    path = os.path.join(home, "history.jsonl")
    rows = []
    if os.path.exists(path):
        with open(path, errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        pass
    return rows


def forecast(rows, mount, guard_bytes, hours=(6, 12, 24)):
    """Project when a mount's free bytes cross a guard line, from the
    steepest recent slope. A projection is an offer to think, never a
    dispatch: it says when, at the recent worst pace, room runs out."""
    out = {}
    if len(rows) < 4:
        return out
    latest = rows[-1]
    latest_free = (latest.get("free") or {}).get(mount)
    if latest_free is None:
        return out
    def ts_of(row):
        return time.mktime(time.strptime(row["ts"], "%Y-%m-%dT%H:%M:%SZ")) \
            - time.timezone
    latest_ts = ts_of(latest)
    for span in hours:
        past = [r for r in rows
                if latest_ts - ts_of(r) <= span * 3600
                and (r.get("free") or {}).get(mount) is not None]
        if len(past) < 2:
            continue
        first = past[0]
        dt = latest_ts - ts_of(first)
        if dt <= 0:
            continue
        slope = ((first["free"][mount] - latest_free) / dt)  # bytes/s lost
        if slope <= 0:
            out[str(span)] = {"crossing": None}
            continue
        seconds = (latest_free - guard_bytes) / slope
        out[str(span)] = {
            "crossing_in_hours": round(seconds / 3600.0, 1)
            if seconds > 0 else 0.0}
    return out
