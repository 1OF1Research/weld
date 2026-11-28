"""Census: what a disk actually holds, priced in allocated bytes.

A file's apparent size is what its content would fill; its allocated
size is the room it truly takes. Sparse files make the two differ by
orders of magnitude, so every figure here is allocated first
(st_blocks x 512, the filesystem's own accounting), with the apparent
size carried beside it and the gap named when it matters.
"""

import os
import subprocess
import time

FAMILIES = {
    "models": ("model", "models", "weights", ".gguf", "safetensors"),
    "code": ("src", "repo", "repos", "code", ".git"),
    "builds": ("target", "build", "dist", "node_modules"),
    "media": (".mp4", ".mkv", ".wav", ".flac", ".mp3", ".png", ".jpg"),
    "data": ("data", ".jsonl", ".csv", ".parquet", ".db"),
    "backups": ("backup", "backups", "snapshot", "archive"),
    "caches": (".cache", "cache", "__pycache__"),
}

UNCLAIMED_MIN = 512 * 1024 * 1024
UNCLAIMED_AGE = 7 * 24 * 3600


def _family(path):
    low = path.lower()
    for name, marks in FAMILIES.items():
        if any(m in low for m in marks):
            return name
    return "other"


def census(root, timeout=240):
    """One bounded find pass. Returns folder totals (depth 3), the
    largest files, family totals, and the unclaimed list: folders of
    at least 512 MB allocated, untouched for a week, with no process
    holding them and no marker file naming an owner."""
    root = os.path.realpath(root)
    cmd = ["find", root, "-xdev", "-type", "f", "-printf",
           "%s\t%b\t%T@\t%p\n"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True,
                             timeout=timeout)
        lines = out.stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        lines = []
    now = time.time()
    folders = {}
    files = []
    families = {}
    total_alloc = 0
    total_apparent = 0
    for line in lines:
        parts = line.split("\t", 3)
        if len(parts) != 4:
            continue
        try:
            apparent = int(parts[0])
            alloc = int(parts[1]) * 512
            mtime = float(parts[2])
        except ValueError:
            continue
        path = parts[3]
        total_alloc += alloc
        total_apparent += apparent
        fam = _family(path)
        fslot = families.setdefault(fam, {"bytes": 0, "alloc_bytes": 0})
        fslot["bytes"] += apparent
        fslot["alloc_bytes"] += alloc
        rel = os.path.relpath(path, root)
        parts_rel = rel.split(os.sep)
        for depth in range(1, min(3, len(parts_rel)) + 1):
            key = os.sep.join(parts_rel[:depth])
            slot = folders.setdefault(key, {"bytes": 0, "alloc_bytes": 0,
                                            "newest": 0.0})
            slot["bytes"] += apparent
            slot["alloc_bytes"] += alloc
            slot["newest"] = max(slot["newest"], mtime)
        files.append({"path": path, "bytes": apparent,
                      "alloc_bytes": alloc, "mtime": mtime})
    files.sort(key=lambda f: -f["alloc_bytes"])
    held = set()
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                held.add(os.path.realpath("/proc/%s/cwd" % name))
            except OSError:
                pass
    unclaimed = []
    for key, slot in folders.items():
        if slot["alloc_bytes"] < UNCLAIMED_MIN:
            continue
        full = os.path.join(root, key)
        if now - slot["newest"] < UNCLAIMED_AGE:
            continue
        if any(full == h or full.startswith(h.rstrip("/") + "/")
               for h in held):
            continue
        if os.path.exists(os.path.join(full, "OWNER")) or \
                os.path.exists(os.path.join(full, "CLAIMED")):
            continue
        unclaimed.append({"path": full, "alloc_bytes": slot["alloc_bytes"],
                          "bytes": slot["bytes"]})
    unclaimed.sort(key=lambda u: -u["alloc_bytes"])
    return {"root": root,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "total_bytes": total_apparent, "total_alloc_bytes": total_alloc,
            "folders": folders, "families": families,
            "largest_files": files[:25], "unclaimed": unclaimed[:25]}
