"""Emergency clear: earn room back when there is no room.

This runs only in a true emergency — a filesystem under the guard
line, or a stated need that cannot fit. It clears only what the
inspection proved clearable (reacquirable, or stale-rebuildable with
a frozen recipe), largest first, until the target is reached. It
never touches records, proofs, checkpoints, ledgers, or weld's own
home; it re-checks that a folder is unused before every removal; a
single item above the large line is refused and named, for a person
to decide. Dry-run is the default.
"""

import os
import subprocess

from .inspect import classify

GUARD_FREE = 5 * 1024 ** 3
TARGET_FREE = 12 * 1024 ** 3
LARGE_ITEM = 20 * 1024 ** 3
PROTECTED_WORDS = ("receipt", "state", "result", "checkpoint",
                   "ledger", "book", "proof", "record")
REFUSAL_EXIT = 3


def _free(path):
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize


def _protected(path, weld_home):
    low = os.path.basename(path.rstrip("/")).lower()
    if any(w in low for w in PROTECTED_WORDS):
        return True
    real = os.path.realpath(path)
    home = os.path.realpath(weld_home)
    return real == home or real.startswith(home.rstrip("/") + "/")


def emergency_clear(folder, recipes_dir, weld_home, need_bytes=None,
                    live=False):
    folder = os.path.realpath(folder)
    if folder == "/":
        return {"refused": "root-protected",
                "reason": "the filesystem root is never a clear folder"}
    free = _free(folder)
    emergency = free < GUARD_FREE or \
        (need_bytes is not None and free < need_bytes)
    if not emergency:
        return {"refused": "emergency-not-present",
                "free_bytes": free,
                "reason": "room is not at the guard line and no "
                          "unmet need was stated"}
    from .inspect import inspect
    rows = inspect(folder, recipes_dir)
    clearable = [r for r in rows
                 if r["class"] in ("reacquirable", "stale-rebuildable")]
    actions = []
    refused = []
    gained = 0
    for row in clearable:
        if free + gained >= TARGET_FREE and \
                (need_bytes is None or free + gained >= need_bytes):
            break
        path = row["path"]
        if _protected(path, weld_home):
            refused.append({"path": path, "reason": "protected"})
            continue
        if row["alloc_bytes"] is None:
            refused.append({"path": path,
                            "reason": "allocated size unmeasured"})
            continue
        if row["alloc_bytes"] > LARGE_ITEM:
            refused.append({"path": path,
                            "reason": "single item above the large "
                                      "line — a person's decision"})
            continue
        try:
            before = os.lstat(path)
            identity = (before.st_dev, before.st_ino)
        except OSError:
            refused.append({"path": path, "reason": "gone on re-check"})
            continue
        again = classify(path, recipes_dir)
        try:
            after = os.lstat(path)
        except OSError:
            refused.append({"path": path, "reason": "gone on re-check"})
            continue
        if (after.st_dev, after.st_ino) != identity:
            refused.append({"path": path,
                            "reason": "a different folder on re-check"})
            continue
        if again["alloc_bytes"] is None:
            refused.append({"path": path,
                            "reason": "allocated size unmeasured "
                                      "on re-check"})
            continue
        if again["class"] not in ("reacquirable", "stale-rebuildable"):
            refused.append({"path": path,
                            "reason": "class changed on re-check: %s"
                                      % again["class"]})
            continue
        if again["alloc_bytes"] <= 0:
            refused.append({"path": path,
                            "reason": "removal earns no room"})
            continue
        if again["alloc_bytes"] > LARGE_ITEM:
            refused.append({"path": path,
                            "reason": "single item above the large "
                                      "line on re-check — a person's "
                                      "decision"})
            continue
        if live:
            subprocess.run(["rm", "-rf", "--", path], check=False)
            if os.path.exists(path):
                refused.append({"path": path,
                                "reason": "removal did not complete"})
                continue
        actions.append({"path": path, "bytes": again["alloc_bytes"],
                        "class": again["class"]})
        gained += again["alloc_bytes"]
    return {"folder": folder, "live": live, "free_before": free,
            "actions": actions, "refused": refused,
            "free_after": _free(folder) if live else free + gained}
