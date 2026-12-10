"""The weld command: one pass per run, no daemon.

  weld run            sense the machine, write state and history
  weld summary        print the latest state in plain lines
  weld history        print the compact history (or --forecast)
  weld diskpolicy     run the disk policy (--live to act; default is
                      shadow — records what it would do, removes
                      nothing)
  weld census [path]  allocated-bytes census of a folder tree
  weld inspect <dir>  classify a folder's heavy children
  weld clear <dir>    guarded emergency clear (--live to act)
  weld drift <file>   check written claims against the live machine

WELD_HOME chooses where weld keeps its records (default ~/weld).
"""

import json
import os
import sys

from . import sense, state, diskpolicy, census, inspect, clear, drift


def _home():
    home = state.home_dir()
    os.makedirs(home, exist_ok=True)
    os.makedirs(os.path.join(home, "recipes"), exist_ok=True)
    return home


def _gb(n):
    return "%.1f GB" % (n / (1024 ** 3)) if n is not None else "?"


def _service_names(services, status):
    # State written before the three-valued status carries only up.
    def status_of(svc):
        if svc.get("status"):
            return svc["status"]
        return "up" if svc.get("up") else "down"
    return [s["name"] for s in services if status_of(s) == status]


def _print_services(services, prefix=""):
    down = _service_names(services, "down")
    print("%sservices down: %s"
          % (prefix, ", ".join(down) if down else "none"))
    unverifiable = _service_names(services, "unverifiable")
    if unverifiable:
        print("services unverifiable: %s" % ", ".join(unverifiable))


def cmd_run():
    home = _home()
    sensed = sense.sense_all(home)
    state.write_state(home, sensed)
    state.append_history(home, sensed)
    _print_services(sensed["services"], "weld: state written; ")
    return 0


def cmd_summary():
    home = _home()
    current = state.read_state(home)
    if not current:
        print("weld: no state yet — run `weld run` first")
        return 3
    s = current["sense"]
    print("host: %s (%s cores)" % (s["host"]["hostname"],
                                   s["host"]["cores"]))
    print("load: %s" % s["load"]["load1"])
    print("memory used: %s%%" % s["memory"]["used_pct"])
    for mount, v in sorted(s["storage"].items()):
        print("disk %s: %s free" % (mount, _gb(v["free_bytes"])))
    if s["gpu"].get("present"):
        print("gpu: %s, %s C" % (s["gpu"]["name"],
                                 s["gpu"]["temperature_c"]))
    _print_services(s["services"])
    print("failed units: %s" % (s["failed_units"].get("count")
                                if s["failed_units"].get("supported")
                                else "n/a"))
    return 0


def cmd_history(args):
    home = _home()
    rows = state.read_history(home)
    if "--forecast" in args:
        current = state.read_state(home)
        mounts = list((current or {}).get("sense", {})
                      .get("storage", {}).keys())
        for mount in mounts:
            print(mount, json.dumps(state.forecast(
                rows, mount, diskpolicy.EMERGENCY_FREE)))
        return 0
    tail = 10
    if "--tail" in args:
        tail = int(args[args.index("--tail") + 1])
    for row in rows[-tail:]:
        print(json.dumps(row, sort_keys=True))
    return 0


def cmd_diskpolicy(args):
    home = _home()
    record = diskpolicy.run(home, live="--live" in args)
    diskpolicy.record_run(home, record)
    print(json.dumps(record, indent=1, sort_keys=True))
    return 0


def cmd_census(args):
    root = args[0] if args else os.path.expanduser("~")
    result = census.census(root)
    print(json.dumps(result, indent=1, sort_keys=True))
    return 0


def cmd_inspect(args):
    home = _home()
    rows = inspect.inspect(args[0], os.path.join(home, "recipes"))
    for row in rows:
        print("%12s  %-18s %s — %s" % (_gb(row["alloc_bytes"]),
                                       row["class"], row["path"],
                                       row["reason"]))
    return 0


def cmd_clear(args):
    home = _home()
    result = clear.emergency_clear(args[0],
                                   os.path.join(home, "recipes"),
                                   home, live="--live" in args)
    print(json.dumps(result, indent=1, sort_keys=True))
    return 3 if result.get("refused") else 0


def cmd_drift(args):
    claims = drift.load_claims(args[0])
    results = drift.check(claims)
    for row in results:
        print("%-10s wanted %-24s live %-24s %s"
              % (row["claim"], row["wanted"], row["live"],
                 row["verdict"]))
    return 4 if any(r["verdict"] == "mismatch" for r in results) else 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    table = {"run": cmd_run, "summary": cmd_summary,
             "history": lambda: cmd_history(rest),
             "diskpolicy": lambda: cmd_diskpolicy(rest),
             "census": lambda: cmd_census(rest),
             "inspect": lambda: cmd_inspect(rest),
             "clear": lambda: cmd_clear(rest),
             "drift": lambda: cmd_drift(rest)}
    if cmd not in table:
        print("weld: unknown command %r" % cmd)
        print(__doc__)
        return 2
    return table[cmd]()


if __name__ == "__main__":
    sys.exit(main())
