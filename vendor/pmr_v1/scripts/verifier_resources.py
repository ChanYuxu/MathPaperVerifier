"""Sample the verification host and command processes on macOS and Linux."""
from __future__ import annotations

from collections import defaultdict
import ctypes
from datetime import datetime, timezone
from functools import cache
import math
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import time


def native_output(*argv):
    try:
        result = subprocess.run(argv, capture_output=True, timeout=1,
                                env={**os.environ, "LC_ALL": "C"})
        return result.stdout if result.returncode == 0 else b""
    except (OSError, subprocess.SubprocessError):
        return b""


@cache
def mach_host():
    lib = ctypes.CDLL(None)
    with_host = lib.mach_host_self
    with_host.restype = ctypes.c_uint32
    return lib, with_host()


def darwin_cpu_ticks():
    # HOST_CPU_LOAD_INFO returns user, system, idle and nice 32-bit ticks.
    lib, host = mach_host()
    ticks = (ctypes.c_uint32 * 4)()
    count = ctypes.c_uint32(len(ticks))
    if lib.host_statistics(host, 3, ctypes.byref(ticks), ctypes.byref(count)) == 0 and count.value == len(ticks):
        return tuple(ticks)
    return ()


def cpu_load(previous, current, system):
    if not previous or not current or len(previous) != len(current):
        return None, None
    delta = [after - before for before, after in zip(previous, current)]
    if system == "Darwin":
        # The kernel counters wrap after 2^32 ticks, especially on large hosts.
        delta = [value % (1 << 32) for value in delta]
        idle, wait = delta[2], None
    else:
        idle, wait = delta[3], delta[4] if len(delta) > 4 else 0
    total = sum(delta)
    if min(delta) < 0 or total <= 0:
        return None, None
    return round((total - idle - (wait or 0)) / total * 100, 1), (
        round(wait / total * 100, 1) if wait is not None else None)


def memory_usage(total, available, *, estimated=False):
    if not 0 <= available <= total or total <= 0:
        return None
    return {"total_bytes": total, "available_bytes": available, "used_bytes": total - available,
            "estimated_available": estimated}


def darwin_memory():
    # vm_stat's free count includes speculative pages. Inactive pages are
    # reclaimable, so the available figure is labelled as an approximation.
    text = native_output("/usr/bin/vm_stat").decode("ascii", errors="replace")
    counters = dict(re.findall(r"^Pages (free|inactive):\s+(\d+)\.", text, re.M))
    if counters.keys() != {"free", "inactive"}:
        return None
    size = os.sysconf("SC_PAGE_SIZE")
    total = os.sysconf("SC_PHYS_PAGES") * size
    return memory_usage(total, min(total, sum(map(int, counters.values())) * size), estimated=True)


def linux_memory():
    fields = dict(re.findall(r"^(MemTotal|MemAvailable):\s+(\d+) kB",
                             Path("/proc/meminfo").read_text(encoding="ascii"), re.M))
    if fields.keys() == {"MemTotal", "MemAvailable"}:
        return memory_usage(int(fields["MemTotal"]) * 1024, int(fields["MemAvailable"]) * 1024)
    return None


def disk_counters(system, device):
    if system == "Linux":
        major, minor = str(os.major(device)), str(os.minor(device))
        for row in Path("/proc/diskstats").read_text(encoding="ascii").splitlines():
            fields = row.split()
            if len(fields) >= 10 and fields[:2] == [major, minor]:
                return "filesystem", int(fields[5]) * 512, int(fields[9]) * 512
    elif system == "Darwin":
        raw = native_output("/usr/sbin/ioreg", "-a", "-r", "-d", "1", "-c", "IOBlockStorageDriver")
        if raw:
            drives = plistlib.loads(raw)
            values = [(stats.get("Bytes (Read)"), stats.get("Bytes (Write)"))
                      for drive in drives for stats in [drive.get("Statistics", {})]]
            if values and all(type(read) is int and type(write) is int for read, write in values):
                return "host", sum(row[0] for row in values), sum(row[1] for row in values)
    return None


def try_read(read, default=None):
    try:
        return read()
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, plistlib.InvalidFileException):
        return default


def workspace_storage(root):
    """Measure the selected run on its current volume in allocated blocks."""
    usage = shutil.disk_usage(root)
    # du counts in-tree hard links once and stays on this filesystem without
    # following symlinks into shared dependencies or other workspaces.
    raw = native_output("du", "-P", "-x", "-s", "-k", str(Path(root).resolve()))
    size = re.match(rb"^([0-9]+)[ \t]", raw)
    return {"total_bytes": usage.total, "used_bytes": usage.used, "available_bytes": usage.free,
            "project_bytes": int(size[1]) * 1024 if size else None}


class MachineSampler:
    def __init__(self):
        self.system = platform.system()
        self.environment = {"os": "macOS " + platform.mac_ver()[0] if self.system == "Darwin" else
                            " ".join((self.system, platform.release())), "logical_cpus": os.cpu_count()}
        self.device = self.reading = self.ticks = self.disk = self.last_sample = None

    def sample(self, root):
        now = time.monotonic()
        device = Path(root).stat().st_dev
        if device == self.device and self.last_sample is not None and now - self.last_sample < 1.5:
            return self.reading
        loads = try_read(os.getloadavg)
        storage = try_read(lambda: shutil.disk_usage(root))
        memory, uptime, ticks = None, None, ()
        if self.system == "Linux":
            ticks = try_read(lambda: tuple(map(int, Path("/proc/stat").read_text(encoding="ascii")
                                              .splitlines()[0].split()[1:9])), ())
            memory = try_read(linux_memory)
            uptime = try_read(lambda: int(float(Path("/proc/uptime").read_text(encoding="ascii").split()[0])))
        elif self.system == "Darwin":
            ticks = try_read(darwin_cpu_ticks, ())
            memory = try_read(darwin_memory)
            uptime = try_read(lambda: int(time.clock_gettime(time.CLOCK_MONOTONIC_RAW)))
        cpu, wait = cpu_load(self.ticks, ticks, self.system)
        disk = try_read(lambda: disk_counters(self.system, device))
        io = None
        if (disk and self.disk and device == self.device and disk[0] == self.disk[0]
                and now > self.last_sample and disk[1] >= self.disk[1] and disk[2] >= self.disk[2]):
            seconds = now - self.last_sample
            io = {"scope": disk[0], "read_bytes_per_second": round((disk[1] - self.disk[1]) / seconds),
                  "write_bytes_per_second": round((disk[2] - self.disk[2]) / seconds)}
        self.device, self.last_sample, self.ticks, self.disk = device, now, ticks, disk
        self.reading = {"sampled_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "environment": self.environment, "cpu_percent": cpu, "io_wait_percent": wait,
                        "memory": memory, "storage": {"total_bytes": storage.total, "used_bytes": storage.used,
                                                     "available_bytes": storage.free} if storage else None,
                        "load_average": loads, "uptime_seconds": uptime, "io": io}
        return self.reading


def process_groups():
    """One POSIX process sample. Arguments are used only to name Lean files."""
    raw = native_output("ps", "-axww", "-o", "pid=,ppid=,pgid=,pcpu=,rss=,args=")
    if not raw:
        return None
    groups = defaultdict(list)
    for line in raw.decode("utf-8", errors="replace").splitlines():
        columns = line.split(None, 5)
        if len(columns) != 6:
            continue
        try:
            pid, parent, group = map(int, columns[:3])
            cpu, rss = float(columns[3]), int(columns[4])
        except ValueError:
            continue
        if math.isfinite(cpu) and cpu >= 0 and rss >= 0:
            groups[group].append((pid, parent, cpu, rss, columns[5]))
    return groups


def process_usage(row, groups, cwd):
    if groups is None:
        return None
    members = {item[0]: item for item in groups.get(row["pid"], [])}
    if not any(pid == row["pid"] and (row.get("owner_pid") is None or parent == row["owner_pid"])
               for pid, parent, _, _, _ in members.values()):
        return None
    children = defaultdict(list)
    for group in groups.values():
        for item in group:
            children[item[1]].append(item)
    pending = list(members)
    while pending:
        for item in children[pending.pop()]:
            pid = item[0]
            if pid not in members:
                members[pid] = item
                pending.append(pid)
    targets = set()
    for _, _, _, _, command in members.values():
        executable, _, rest = command.partition(" ")
        if Path(executable).name != "lean":
            continue
        match = re.search(re.escape(str(cwd).rstrip("/") + "/") + r"([^\n]+?\.lean)(?=\s|$)", rest)
        if match:
            targets.add(match[1])
        else:
            source = next((arg for arg in rest.split() if arg.endswith(".lean") and not arg.startswith("-")), None)
            if source:
                targets.add(Path(source).name)
    return {"cpu_percent": round(sum(item[2] for item in members.values()), 1),
            "memory_bytes": sum(item[3] for item in members.values()) * 1024, "process_count": len(members),
            "lean_targets": sorted(targets)}


class DarwinUsage(ctypes.Structure):
    # sys/resource.h: rusage_info_v2
    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [
        (name, ctypes.c_uint64) for name in (
            "user_time", "system_time", "idle_wakeups", "interrupt_wakeups", "pageins", "wired_size",
            "resident_size", "footprint", "start_time", "exit_time", "child_user_time", "child_system_time",
            "child_idle_wakeups", "child_interrupt_wakeups", "child_pageins", "child_elapsed_time",
            "disk_bytes_read", "disk_bytes_written")]


def darwin_lean_target(lib, pid, cwd):
    # CTL_KERN / KERN_PROCARGS2: argc, executable, padding, then argv.
    # Limit extraction to argv of the owned Lean process.
    mib = (ctypes.c_int * 3)(1, 49, pid)
    data = ctypes.create_string_buffer(262144)
    length = ctypes.c_size_t(len(data))
    if lib.sysctl(mib, len(mib), data, ctypes.byref(length), None, 0) != 0:
        return None
    raw = data.raw[:length.value]
    argc = int.from_bytes(raw[:4], sys.byteorder)
    if argc < 2:
        return None
    args = raw[4:].partition(b"\0")[2].lstrip(b"\0").split(b"\0", argc)[:argc]
    for arg in args[1:]:
        if arg.endswith(b".lean") and not arg.startswith(b"-"):
            path = Path(arg.decode("utf-8", errors="replace"))
            if not path.is_absolute():
                return path.as_posix()
            return path.relative_to(cwd).as_posix() if path.is_relative_to(cwd) else path.name
    return None


def darwin_identity(lib, pid):
    # sys/proc_info.h: PROC_PIDT_SHORTBSDINFO, sixteen 32-bit cells.
    info = (ctypes.c_uint32 * 16)()
    if lib.proc_pidinfo(pid, 13, ctypes.c_uint64(0), info, ctypes.sizeof(info)) != ctypes.sizeof(info):
        return None
    return info[1], info[2], bytes(info)[16:32].partition(b"\0")[0]


def darwin_process_members(lib, group):
    """Include children that started a separate process group."""
    pids = (ctypes.c_int32 * 4096)()
    length = lib.proc_listpgrppids(group, pids, ctypes.sizeof(pids))
    if not 0 < length < len(pids):
        return None
    pending = [(pid, None) for pid in pids[:length]]
    members = {}
    while pending:
        pid, parent = pending.pop()
        if pid in members:
            continue
        info = darwin_identity(lib, pid)
        if info is None or (info[1] != group if parent is None else info[0] != parent):
            continue
        members[pid] = info
        length = lib.proc_listchildpids(pid, pids, ctypes.sizeof(pids))
        if length >= len(pids) or len(members) >= len(pids):
            return None
        pending.extend((child, pid) for child in pids[:max(0, length)])
    return members


class DarwinGroupSampler:
    """Observe an owned command and its descendants through libproc."""
    def __init__(self):
        self.readings = {}
        self.at = None

    def sample(self, row, cwd):
        lib, _ = mach_host()
        group = row["pid"]
        identity = darwin_identity(lib, group)
        if identity is None or identity[:2] != (row["owner_pid"], group):
            return None
        members = darwin_process_members(lib, group)
        if members is None or members.get(group) != identity:
            return None
        now = time.monotonic_ns()
        memory, targets, readings = 0, set(), {}
        for pid, info in members.items():
            stat = DarwinUsage()
            if lib.proc_pid_rusage(pid, 2, ctypes.byref(stat)) != 0:
                continue
            memory += stat.resident_size
            readings[pid, stat.start_time] = (stat.user_time + stat.system_time,
                                             stat.disk_bytes_read, stat.disk_bytes_written)
            if info[2] == b"lean":
                target = darwin_lean_target(lib, pid, Path(cwd))
                if target:
                    targets.add(target)
        cpu, io = None, None
        overlap = readings.keys() & self.readings.keys()
        if overlap and now > self.at:
            differences = [tuple(after - before for after, before in zip(readings[key], self.readings[key]))
                           for key in overlap]
            cpu_ns, read, written = (sum(column) for column in zip(*differences))
            period = now - self.at
            cpu = round(cpu_ns / period * 100, 1)
            io = {"scope": "process", "read_bytes_per_second": round(read / period * 1e9),
                  "write_bytes_per_second": round(written / period * 1e9)}
        self.readings, self.at = readings, now
        return {"cpu_percent": cpu, "memory_bytes": memory, "process_count": len(readings),
                "lean_targets": sorted(targets), "io": io} if readings else None


class CommandSampler:
    """Retain the last actual sample and sampled RSS peak with the command."""
    def __init__(self):
        self.host = MachineSampler()
        self.darwin = DarwinGroupSampler() if self.host.system == "Darwin" else None
        self.sampled = None
        self.peak_rss = None
        self.last_sample = 0.0

    def sample(self, process, cwd, run):
        now = time.monotonic()
        if self.sampled is not None and now - self.last_sample < 2:
            return self.sampled
        usage = try_read(lambda: self.darwin.sample(process, cwd)) if self.darwin else (
            process_usage(process, process_groups(), cwd))
        if usage is not None:
            self.peak_rss = max(self.peak_rss or 0, usage["memory_bytes"])
        self.last_sample = now
        self.sampled = {"machine": try_read(lambda: self.host.sample(run)), "peak_rss_bytes": self.peak_rss,
                        "process": usage}
        return self.sampled
