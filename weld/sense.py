"""Sensing: read the machine as it is, as the user weld runs as.

Every read is best-effort and honest: a part that cannot be read says
so in its own shape instead of borrowing a guess. Nothing here needs
elevated rights, and nothing here changes the machine.
"""

import json
import os
import socket
import subprocess
import time


def _read(path):
    try:
        with open(path, "r", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def _run(argv, timeout=10):
    try:
        out = subprocess.run(argv, capture_output=True, text=True,
                             timeout=timeout)
        return out.returncode, out.stdout
    except (OSError, subprocess.TimeoutExpired):
        return None, ""


def load():
    try:
        one, five, fifteen = os.getloadavg()
    except OSError:
        one = five = fifteen = None
    return {"load1": one, "load5": five, "load15": fifteen,
            "cores": os.cpu_count()}


def memory():
    info = {}
    raw = _read("/proc/meminfo") or ""
    for line in raw.splitlines():
        if ":" in line:
            key, rest = line.split(":", 1)
            parts = rest.split()
            if parts and parts[0].isdigit():
                info[key] = int(parts[0]) * 1024
    total = info.get("MemTotal")
    avail = info.get("MemAvailable")
    swap_total = info.get("SwapTotal", 0)
    swap_free = info.get("SwapFree", 0)
    used_pct = None
    if total and avail is not None:
        used_pct = round(100.0 * (total - avail) / total, 1)
    return {"total_bytes": total, "available_bytes": avail,
            "used_pct": used_pct,
            "swap_total_bytes": swap_total,
            "swap_used_bytes": swap_total - swap_free}


def storage(mounts):
    out = {}
    for mount in mounts:
        try:
            st = os.statvfs(mount)
        except OSError:
            continue
        out[mount] = {
            "total_bytes": st.f_blocks * st.f_frsize,
            "free_bytes": st.f_bavail * st.f_frsize,
        }
    return out


def mounts_of_interest(extra):
    """Root, plus every real local mount, plus caller-named paths."""
    found = {"/"}
    raw = _read("/proc/mounts") or ""
    skip_fs = {"proc", "sysfs", "tmpfs", "devpts", "devtmpfs",
               "cgroup", "cgroup2", "overlay", "squashfs", "autofs",
               "mqueue", "debugfs", "tracefs", "securityfs", "pstore",
               "bpf", "configfs", "fusectl", "hugetlbfs", "ramfs",
               "binfmt_misc", "efivarfs", "nsfs", "fuse.gvfsd-fuse"}
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] not in skip_fs:
            found.add(parts[1].replace("\\040", " "))
    for path in extra or []:
        found.add(path)
    by_device = {}
    for path in sorted(found, key=len):
        try:
            dev = os.stat(path).st_dev
        except OSError:
            continue
        by_device.setdefault(dev, path)
    keep = set(by_device.values())
    for path in extra or []:
        keep.add(path)
    return sorted(keep)


def processes(top_n=5):
    """Top processes by processor time and by memory, from /proc."""
    rows = []
    clk = os.sysconf("SC_CLK_TCK")
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        stat = _read("/proc/%s/stat" % name)
        if not stat:
            continue
        try:
            rparen = stat.rindex(")")
            comm = stat[stat.index("(") + 1:rparen]
            fields = stat[rparen + 2:].split()
            ticks = int(fields[11]) + int(fields[12])
        except (ValueError, IndexError):
            continue
        status = _read("/proc/%s/status" % name) or ""
        rss = 0
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    rss = int(parts[1]) * 1024
        rows.append({"pid": int(name), "comm": comm,
                     "cpu_time_s": round(ticks / clk, 1),
                     "rss_bytes": rss})
    by_cpu = sorted(rows, key=lambda r: -r["cpu_time_s"])[:top_n]
    by_mem = sorted(rows, key=lambda r: -r["rss_bytes"])[:top_n]
    return {"by_cpu_time": by_cpu, "by_rss": by_mem, "count": len(rows)}


def gpu():
    rc, out = _run(["nvidia-smi",
                    "--query-gpu=name,memory.total,memory.used,"
                    "temperature.gpu,utilization.gpu",
                    "--format=csv,noheader,nounits"], timeout=8)
    if rc != 0 or not out.strip():
        return {"present": False}
    parts = [p.strip() for p in out.strip().splitlines()[0].split(",")]
    def num(i):
        try:
            return float(parts[i])
        except (IndexError, ValueError):
            return None
    return {"present": True, "name": parts[0] if parts else None,
            "vram_mb": num(1), "vram_used_mb": num(2),
            "temperature_c": num(3), "utilization_pct": num(4)}


def services(registry):
    """Greet each registered service: connect, read its own greeting,
    compare the expected opening bytes.

    Status is three-valued. A refused connection, or a connection
    that then fails to greet as expected, is down: the port was
    reached and no right answer came. Any other failure to connect
    (a timeout, no route, a wall) is unverifiable, never down: this
    seat could not reach the port, so it knows nothing about the
    service. ``up`` is True, False, or None to match."""
    results = []
    for svc in registry or []:
        entry = {"name": svc.get("name"), "port": svc.get("port"),
                 "revenue": bool(svc.get("revenue"))}
        expect = (svc.get("expect") or "").encode()
        try:
            sock = socket.create_connection(("127.0.0.1", svc["port"]),
                                            timeout=4)
        except ConnectionRefusedError as exc:
            entry.update(status="down", up=False,
                         error=type(exc).__name__)
            results.append(entry)
            continue
        except OSError as exc:
            entry.update(status="unverifiable", up=None,
                         error=type(exc).__name__)
            results.append(entry)
            continue
        try:
            with sock:
                sock.settimeout(4)
                banner = sock.recv(256)
        except OSError as exc:
            # Reached, then no greeting: that is the service's answer.
            entry.update(status="down", up=False,
                         error=type(exc).__name__)
            results.append(entry)
            continue
        entry["greeting"] = banner.decode(errors="replace").strip()
        entry["up"] = banner.startswith(expect) if expect else bool(banner)
        entry["status"] = "up" if entry["up"] else "down"
        results.append(entry)
    return results


def docker():
    """Daemon life is read from the process table, which any user may
    see. The container list is asked of the engine API only as far as
    this seat's own rights reach; where the socket is group-walled,
    the answer says so instead of borrowing privilege."""
    daemon_pid = None
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        comm = (_read("/proc/%s/comm" % name) or "").strip()
        if comm == "dockerd":
            daemon_pid = int(name)
            break
    if daemon_pid is None:
        return {"present": False}
    result = {"present": True, "daemon_up": True, "daemon_pid": daemon_pid,
              "api": False}
    sock_path = "/var/run/docker.sock"
    if not os.path.exists(sock_path):
        result["api_reason"] = "no socket"
        return result
    try:
        req = ("GET /version HTTP/1.0\r\nHost: docker\r\n\r\n").encode()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(4)
            sock.connect(sock_path)
            sock.sendall(req)
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 65536:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
        body = data.split(b"\r\n\r\n", 1)[1] if b"\r\n\r\n" in data else b""
        version = json.loads(body.decode(errors="replace"))
        result["api"] = True
        result["version"] = version.get("Version")
    except (OSError, ValueError) as exc:
        result["api_reason"] = type(exc).__name__
    return result


def failed_units():
    rc, out = _run(["systemctl", "--failed", "--no-legend", "--no-pager"],
                   timeout=8)
    if rc is None:
        return {"supported": False, "reason": "systemctl not available"}
    units = []
    for line in out.splitlines():
        line = line.strip().lstrip("●").strip()
        if line:
            units.append({"name": line.split()[0]})
    return {"supported": True, "count": len(units), "units": units}


def tailscale():
    rc, out = _run(["tailscale", "status", "--json"], timeout=8)
    if rc is None or rc != 0:
        return {"present": False}
    try:
        data = json.loads(out)
    except ValueError:
        return {"present": False}
    peers = data.get("Peer") or {}
    return {"present": True, "state": data.get("BackendState"),
            "peers": len(peers),
            "peers_online": sum(1 for p in peers.values()
                                if p.get("Online"))}


def sense_all(home):
    registry = []
    reg_path = os.path.join(home, "services.json")
    if os.path.exists(reg_path):
        try:
            registry = json.loads(_read(reg_path) or "[]")
        except ValueError:
            registry = []
    mounts = mounts_of_interest([home])
    return {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": {"hostname": socket.gethostname(),
                 "cores": os.cpu_count()},
        "load": load(),
        "memory": memory(),
        "storage": storage(mounts),
        "processes": processes(),
        "gpu": gpu(),
        "services": services(registry),
        "docker": docker(),
        "failed_units": failed_units(),
        "tailscale": tailscale(),
    }
