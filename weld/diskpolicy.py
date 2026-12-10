"""Disk policy: keep room on the disk, in tiers, from proven classes.

Three tiers, evaluated in order, each re-reading the free bytes:
  maintenance — free below the maintenance line: aged temporary files
    and named caches go, up to the maintenance target.
  emergency — free below the emergency line: younger temporary files
    and the whole user cache join the classes.
  critical — free below the critical line: temporary files aged an
    hour or more, and build outputs, go until the target is reached.

Nothing outside the named classes is ever removed. Files in use are
never touched: before each tier, every process's working directory
and open files are read from /proc, and anything held is skipped.
The default mode is shadow — the policy records what it would do and
removes nothing. Live mode is chosen explicitly.
"""

import json
import os
import stat
import subprocess
import time

GIB = 1024 ** 3
MAINT_TARGET = 18 * GIB
EMERGENCY_FREE = 10 * GIB
TARGET_FREE = 12 * GIB
CRITICAL_FREE = 4 * GIB
MAINT_AGE = 48 * 3600
EMERGENCY_AGE = 24 * 3600
CRITICAL_AGE = 3600

CACHE_DIRS = [".cache/pip", ".cache/uv", ".cargo/registry/cache"]


def maint_free_for(free_bytes_home_is_large):
    return 55 * GIB if free_bytes_home_is_large else 15 * GIB


def _free(path):
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize


def _in_use():
    held = set()
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        for kind in ("cwd",):
            try:
                held.add(os.path.realpath("/proc/%s/%s" % (name, kind)))
            except OSError:
                pass
        fd_dir = "/proc/%s/fd" % name
        try:
            for fd in os.listdir(fd_dir):
                try:
                    held.add(os.path.realpath(os.path.join(fd_dir, fd)))
                except OSError:
                    pass
        except OSError:
            pass
    return held


def _held(path, held):
    real = os.path.realpath(path)
    prefix = real.rstrip("/") + "/"
    for h in held:
        if h == real or h.startswith(prefix):
            return True
    return False


def _measure(path):
    """Measure a whole tree, or return None.

    Returns (allocated, reclaimable, identity). Allocated counts
    directories, each non-directory inode once, and symlinks as
    themselves. Reclaimable is narrower: a non-directory inode is
    credited only when every hard link to it stands inside this
    candidate, so a link outside, or links spread over candidates,
    can never inflate the room a removal is said to earn. Zero
    blocks is a real figure. A corner that cannot be read makes the
    whole measurement unknown (None), never a partial total: an
    unmeasured candidate must stay un-clearable.
    """
    try:
        root = os.lstat(path)
    except OSError:
        return None
    identity = (root.st_dev, root.st_ino)
    if not stat.S_ISDIR(root.st_mode):
        allocated = root.st_blocks * 512
        return (allocated, allocated if root.st_nlink == 1 else 0,
                identity)
    allocated = 0
    reclaimable = 0
    inodes = {}  # (dev, ino) -> [blocks, links seen here, st_nlink]
    stack = [(path, root)]
    while stack:
        cur, cur_st = stack.pop()
        allocated += cur_st.st_blocks * 512
        reclaimable += cur_st.st_blocks * 512
        try:
            with os.scandir(cur) as entries:
                for entry in entries:
                    st = entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(st.st_mode):
                        stack.append((entry.path, st))
                        continue
                    key = (st.st_dev, st.st_ino)
                    seen = inodes.get(key)
                    if seen is None:
                        inodes[key] = [st.st_blocks * 512, 1, st.st_nlink]
                        allocated += st.st_blocks * 512
                    elif seen[0] != st.st_blocks * 512 or \
                            seen[2] != st.st_nlink:
                        return None  # changed mid-scan: unmeasured
                    else:
                        seen[1] += 1
        except OSError:
            return None
    for blocks, here, links in inodes.values():
        if here == links:
            reclaimable += blocks
    return (allocated, reclaimable, identity)


def _size(path):
    """Allocated bytes in a tree, or None when it cannot be measured
    whole. See _measure."""
    measured = _measure(path)
    return None if measured is None else measured[0]


def _entries(path):
    try:
        return [os.path.join(path, n) for n in os.listdir(path)]
    except OSError:
        return []


def _aged(path, min_age, now):
    try:
        return now - os.lstat(path).st_mtime >= min_age
    except OSError:
        return False


def _remove(path):
    if os.path.islink(path) or os.path.isfile(path):
        os.unlink(path)
    else:
        subprocess.run(["rm", "-rf", "--", path], check=False)


def _system_caches(actions, live):
    if live:
        subprocess.run(["journalctl", "--vacuum-size=100M"],
                       capture_output=True, check=False)
        subprocess.run(["apt-get", "clean"], capture_output=True,
                       check=False)
    actions.append({"class": "system-caches",
                    "what": "journal vacuum + package cache"})


def _clear_from(candidates, held, actions, live, need_bytes, label):
    gained = 0
    sized = []
    for path in candidates:
        if _held(path, held):
            continue
        measured = _measure(path)
        if measured is None or measured[1] <= 0:
            continue  # unmeasured, or removal earns no room
        sized.append((measured, path))
    for measured, path in sorted(sized, key=lambda r: r[0][1],
                                 reverse=True):
        if gained >= need_bytes:
            break
        if _held(path, held):
            continue
        # Fresh whole measurement, same object, same figures, or the
        # candidate stays for a later pass.
        if _measure(path) != measured:
            continue
        if live:
            try:
                _remove(path)
            except OSError:
                continue
            if os.path.lexists(path):
                continue
        actions.append({"class": label, "path": path,
                        "bytes": measured[1],
                        "alloc_bytes": measured[0]})
        gained += measured[1]
    return gained

def _build_outputs(home, max_depth=4):
    found = []
    base = os.path.realpath(home)
    for root, dirs, _files in os.walk(base):
        depth = root[len(base):].count(os.sep)
        if depth >= max_depth:
            dirs[:] = []
            continue
        if os.path.basename(root) == "target" and \
                os.path.exists(os.path.join(os.path.dirname(root),
                                            "Cargo.toml")):
            found.append(root)
            dirs[:] = []
    return found


def run(home, live=False, maint_free=None):
    home = os.path.realpath(home)
    now = time.time()
    free_before = _free(home)
    if maint_free is None:
        maint_free = maint_free_for(free_before > 40 * GIB)
    actions = []
    tier = "none"
    tmp = "/tmp"

    def tier_pass(name, line, target, tmp_age, cache_mode, builds):
        nonlocal tier
        if _free(home) >= line:
            return
        tier = name
        held = _in_use()
        _system_caches(actions, live)
        need = target - _free(home)
        if need > 0:
            cands = [p for p in _entries(tmp)
                     if _aged(p, tmp_age, now)]
            _clear_from(cands, held, actions, live, need, "tmp")
        need = target - _free(home)
        if need > 0:
            if cache_mode == "named":
                cands = [os.path.join(home, c) for c in CACHE_DIRS
                         if os.path.exists(os.path.join(home, c))]
                cands = [p for c in cands for p in _entries(c)]
            else:
                cands = _entries(os.path.join(home, ".cache"))
            _clear_from(cands, held, actions, live, need, "caches")
        need = target - _free(home)
        if need > 0 and builds:
            _clear_from(_build_outputs(home), held, actions, live,
                        need, "build-outputs")

    tier_pass("maintenance", maint_free, max(MAINT_TARGET, maint_free),
              MAINT_AGE, "named", False)
    tier_pass("emergency", EMERGENCY_FREE, TARGET_FREE,
              EMERGENCY_AGE, "whole", False)
    tier_pass("critical", CRITICAL_FREE, TARGET_FREE,
              CRITICAL_AGE, "whole", True)

    free_after = _free(home)
    record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "host": os.uname().nodename, "live": live,
              "free_before": free_before, "actions": actions,
              "tier": tier, "free_after": free_after,
              "still_critical": free_after < CRITICAL_FREE}
    return record


def record_run(home, record):
    from .state import atomic_write
    if record["live"]:
        atomic_write(os.path.join(home, "diskpolicy-state.json"),
                     json.dumps(record, indent=1, sort_keys=True))
        if record["tier"] != "none" or record["still_critical"]:
            with open(os.path.join(home, "diskpolicy-log.jsonl"),
                      "a") as fh:
                fh.write(json.dumps(record, sort_keys=True) + "\n")
    else:
        with open(os.path.join(home, "diskpolicy-shadow.jsonl"),
                  "a") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
