"""Reads what this Mac is: chip, GPU, memory, disk, macOS version."""

import ctypes
import ctypes.util
import platform
import re
import shutil
import subprocess
from pathlib import Path

from .budget import SYSTEM_RESERVE, memory_budget


def _sysctl(name: str) -> str | None:
    result = subprocess.run(["/usr/sbin/sysctl", "-n", name], capture_output=True, text=True, timeout=5)
    return result.stdout.strip() or None if result.returncode == 0 else None


def _sysctl_int(name: str) -> int | None:
    value = _sysctl(name)
    return int(value) if value and value.isdigit() else None


def parse_gpu_cores(ioreg_output: str) -> int | None:
    match = re.search(r'"gpu-core-count"\s*=\s*(\d+)', ioreg_output)
    return int(match.group(1)) if match else None


def gpu_cores() -> int | None:
    result = subprocess.run(
        ["/usr/sbin/ioreg", "-r", "-c", "AGXAccelerator", "-d", "1"], capture_output=True, text=True, timeout=5
    )
    return parse_gpu_cores(result.stdout)


def gpu_memory_limit() -> int | None:
    """Metal's recommendedMaxWorkingSetSize. It follows iogpu.wired_limit_mb when the user changes it."""
    try:
        metal = ctypes.CDLL("/System/Library/Frameworks/Metal.framework/Metal")
        objc = ctypes.CDLL(ctypes.util.find_library("objc"))
    except OSError:
        return None
    metal.MTLCreateSystemDefaultDevice.restype = ctypes.c_void_p
    device = metal.MTLCreateSystemDefaultDevice()
    if not device:
        return None
    objc.sel_registerName.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    send = ctypes.CFUNCTYPE(ctypes.c_uint64, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
    return send(device, objc.sel_registerName(b"recommendedMaxWorkingSetSize")) or None


def cpu_clusters() -> list[dict]:
    clusters = []
    for level in range(_sysctl_int("hw.nperflevels") or 0):
        cores = _sysctl_int(f"hw.perflevel{level}.physicalcpu")
        if cores:
            clusters.append({"name": _sysctl(f"hw.perflevel{level}.name") or f"Level {level}", "cores": cores})
    return clusters


def total_memory() -> int:
    total = _sysctl_int("hw.memsize")
    if total is None:
        raise RuntimeError("macOS did not report the memory size")
    return total


def disk_usage(folder: Path):
    """Works also when the folder is gone, for example on an unplugged disk."""
    while not folder.exists():
        folder = folder.parent
    return shutil.disk_usage(folder)


def read_hardware(models_dir: Path) -> dict:
    total = total_memory()
    limit = gpu_memory_limit()
    disk = disk_usage(models_dir)
    return {
        "chip": _sysctl("machdep.cpu.brand_string"),
        "model_identifier": _sysctl("hw.model"),
        "cpu_cores": _sysctl_int("hw.physicalcpu"),
        "cpu_clusters": cpu_clusters(),
        "gpu_cores": gpu_cores(),
        "macos_version": platform.mac_ver()[0],
        "memory_bytes": total,
        "gpu_limit_bytes": limit,
        "system_reserve_bytes": SYSTEM_RESERVE,
        "budget_bytes": memory_budget(total, limit),
        "disk_total_bytes": disk.total,
        "disk_free_bytes": disk.free,
        "models_dir": str(models_dir),
    }
