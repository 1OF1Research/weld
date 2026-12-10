"""Inspection: what a folder is, and whether its room can be earned back.

Each heavy child of a folder is classed:
  needed-now      something holds it, or it was touched recently
  keep-written    records: small written material, kept by shape
  reacquirable    a download or cache that can be fetched again
  stale-rebuildable  a build or environment that can be rebuilt from a
                  recipe — but only once the recipe has been frozen to
                  a file and read back; an unfrozen recipe is no recipe
  unknown         none of the above could be proven

Sizes are allocated bytes. Classes are claims, and each carries the
reason it was given.
"""

import os
import subprocess
import time

STALE_DAYS = 14
RECENT_DAYS = 3
RECORD_EXTS = {".md", ".txt", ".json", ".jsonl", ".log", ".csv",
               ".tsv", ".yaml", ".yml", ".toml"}
DOWNLOAD_MARKS = ("cache", "downloads", ".cache")
BUILD_MARKS = ("target", "node_modules", "dist", "build")


def allocated(path):
    """Allocated bytes for a tree, or None when the whole tree cannot
    be measured. ``du -s -B1`` is deliberate: GNU du's ``-b`` means
    apparent size, so it would price sparse files by length. A nonzero
    du exit is unmeasured, never a partial total presented as whole."""
    try:
        out = subprocess.run(["du", "-s", "-B1", "--", path],
                             capture_output=True, text=True, timeout=120)
        if out.returncode == 0:
            return int(out.stdout.split()[0])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        pass
    return None


def _newest_mtime(path):
    newest = 0.0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                newest = max(newest, os.lstat(os.path.join(root, f)).st_mtime)
            except OSError:
                pass
    return newest


def _in_use(path):
    real = os.path.realpath(path)
    prefix = real.rstrip("/") + "/"
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            cwd = os.path.realpath("/proc/%s/cwd" % name)
        except OSError:
            cwd = None
        if cwd and (cwd == real or cwd.startswith(prefix)):
            return True
        fd_dir = "/proc/%s/fd" % name
        try:
            for fd in os.listdir(fd_dir):
                try:
                    target = os.path.realpath(os.path.join(fd_dir, fd))
                except OSError:
                    continue
                if target == real or target.startswith(prefix):
                    return True
        except OSError:
            pass
    return False


def freeze_recipe(path, recipes_dir):
    """Write the recipe that could rebuild this folder, and read it
    back. Returns the recipe path, or None when no recipe could be
    proven — in which case the folder stays unknown, never stale."""
    os.makedirs(recipes_dir, exist_ok=True)
    name = path.strip("/").replace("/", "-")
    recipe = os.path.join(recipes_dir, name + ".recipe.txt")
    lines = ["# recipe for %s" % path,
             "frozen: %s" % time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                          time.gmtime())]
    git_dir = os.path.join(path, ".git")
    venv_py = os.path.join(path, "bin", "python")
    if os.path.isdir(git_dir):
        try:
            out = subprocess.run(["git", "-C", path, "remote", "get-url",
                                  "origin"], capture_output=True,
                                 text=True, timeout=15)
            head = subprocess.run(["git", "-C", path, "rev-parse", "HEAD"],
                                  capture_output=True, text=True,
                                  timeout=15)
            lines.append("git origin: %s" % out.stdout.strip())
            lines.append("git HEAD: %s" % head.stdout.strip())
        except (OSError, subprocess.TimeoutExpired):
            return None
    elif os.path.exists(venv_py):
        try:
            out = subprocess.run([venv_py, "-m", "pip", "freeze"],
                                 capture_output=True, text=True, timeout=60)
            if out.returncode != 0 or not out.stdout.strip():
                return None
            lines.append("pip freeze:")
            lines.extend(out.stdout.strip().splitlines())
        except (OSError, subprocess.TimeoutExpired):
            return None
    else:
        return None
    with open(recipe, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(recipe) as fh:
        if fh.read() != "\n".join(lines) + "\n":
            return None
    return recipe


def classify(path, recipes_dir):
    now = time.time()
    size = allocated(path)
    if size is None:
        return {"path": path, "alloc_bytes": None, "class": "unknown",
                "reason": "allocated size could not be measured whole"}
    newest = _newest_mtime(path)
    age_days = (now - newest) / 86400.0 if newest else None
    base = os.path.basename(path.rstrip("/")).lower()
    if _in_use(path):
        return {"path": path, "alloc_bytes": size, "class": "needed-now",
                "reason": "a process holds this folder"}
    if age_days is not None and age_days < RECENT_DAYS:
        return {"path": path, "alloc_bytes": size, "class": "needed-now",
                "reason": "touched within %d days" % RECENT_DAYS}
    exts = set()
    for root, _d, files in os.walk(path):
        for f in files:
            exts.add(os.path.splitext(f)[1].lower())
    if exts and exts <= RECORD_EXTS:
        return {"path": path, "alloc_bytes": size,
                "class": "keep-written",
                "reason": "only written records inside"}
    if any(m in base for m in DOWNLOAD_MARKS):
        return {"path": path, "alloc_bytes": size,
                "class": "reacquirable",
                "reason": "a cache or download, fetchable again"}
    stale_shape = any(m in base for m in BUILD_MARKS) or \
        os.path.exists(os.path.join(path, "bin", "python")) or \
        os.path.isdir(os.path.join(path, ".git"))
    if stale_shape and age_days is not None and age_days >= STALE_DAYS:
        recipe = freeze_recipe(path, recipes_dir)
        if recipe:
            return {"path": path, "alloc_bytes": size,
                    "class": "stale-rebuildable",
                    "reason": "rebuildable; recipe frozen at %s" % recipe}
    return {"path": path, "alloc_bytes": size, "class": "unknown",
            "reason": "no class could be proven"}


def inspect(folder, recipes_dir):
    rows = []
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if os.path.isdir(path) and not os.path.islink(path):
            rows.append(classify(path, recipes_dir))
    rows.sort(key=lambda r: -(r["alloc_bytes"] if r["alloc_bytes"] is not None else -1))
    return rows
