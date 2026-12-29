import subprocess

from locai_server.budget import memory_budget
from locai_server.hardware import parse_gpu_cores, read_hardware


def test_parse_gpu_cores():
    assert parse_gpu_cores('  "gpu-core-count" = 20\n') == 20
    assert parse_gpu_cores("nothing here") is None


def test_matches_what_macos_reports(tmp_path):
    info = read_hardware(tmp_path)
    profile = subprocess.run(
        ["/usr/sbin/system_profiler", "SPHardwareDataType"], capture_output=True, text=True, check=True
    ).stdout
    assert f"Chip: {info['chip']}\n" in profile
    assert f"Memory: {info['memory_bytes'] // 1024**3} GB\n" in profile
    assert f"Total Number of Cores: {info['cpu_cores']} " in profile
    assert sum(c["cores"] for c in info["cpu_clusters"]) == info["cpu_cores"]
    assert info["gpu_cores"] > 0
    assert 0 < info["gpu_limit_bytes"] <= info["memory_bytes"]
    assert info["budget_bytes"] == memory_budget(info["memory_bytes"], info["gpu_limit_bytes"])
    assert 0 < info["disk_free_bytes"] < info["disk_total_bytes"]
