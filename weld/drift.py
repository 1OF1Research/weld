"""Drift check: written claims about a machine, read against the
machine itself.

A claims file states what a machine is supposed to be — its kind of
processor, its core count, its memory, whether it has a GPU. The
check reads the live machine and names every claim that no longer
matches, so a written record can never quietly outlive its truth.
"""

import json
import os

from . import sense


def check(claims):
    live = {"hostname": None, "cpu": None, "cores": None,
            "mem_gb": None, "gpu": None}
    import socket
    live["hostname"] = socket.gethostname()
    cpu_raw = ""
    try:
        with open("/proc/cpuinfo", errors="replace") as fh:
            for line in fh:
                if line.startswith("model name"):
                    cpu_raw = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    live["cpu"] = cpu_raw
    live["cores"] = os.cpu_count()
    mem = sense.memory()
    if mem.get("total_bytes"):
        live["mem_gb"] = round(mem["total_bytes"] / (1024 ** 3), 2)
    g = sense.gpu()
    live["gpu"] = g.get("name") if g.get("present") else "none"

    results = []
    for key, want in (claims or {}).items():
        if key == "cpu_contains":
            got, label = live["cpu"], "cpu"
            verdict = "unreadable" if got is None else \
                ("match" if want in got else "mismatch")
        elif key == "mem_gb_approx":
            got, label = live["mem_gb"], "mem_gb"
            verdict = "unreadable" if got is None else \
                ("match" if abs(got - float(want)) <= 1.0
                 else "mismatch")
        else:
            got, label = live.get(key), key
            verdict = "unreadable" if got is None else \
                ("match" if str(got) == str(want) else "mismatch")
        results.append({"claim": label, "wanted": want, "live": got,
                        "verdict": verdict})
    return results


def load_claims(path):
    with open(path) as fh:
        return json.load(fh)
