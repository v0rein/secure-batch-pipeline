import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
VM_MIB = 7.6 * 1024  # 8 GB Docker Desktop VM

# Peak MiB per service, measured on a 7.6 GiB Docker Desktop VM with `docker stats` sampled every 5 to 7 s during
# a full 24-hour GH Archive day (2026-01-15) run by hand plus 20 dashboard page loads. The scheduler is deliberately not listed:
# its cap exists to stop a runaway Spark job, and it measured 3.4 to 3.7 GiB against 4 GiB.
MEASURED_PEAK_MIB = {
    "airflow-webserver": 287, "airflow-dag-processor": 291, "minio": 947,
    "postgres": 80, "dashboard": 208,
}
SCHEDULER_PEAK_MIB = 3695

def _mib(v):
    m = re.fullmatch(r"\$\{\w+:-(\d+)([mg])\}|(\d+)([mg])", str(v))
    assert m, f"unparseable mem value {v!r}"
    n, u = (m[1], m[2]) if m[1] else (m[3], m[4])
    return int(n) * (1024 if u == "g" else 1)

def _services():
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]

def test_every_long_running_service_has_equal_mem_and_swap_limit():
    for name, s in _services().items():
        if name == "pipeline":  # test profile, not started by `up`
            continue
        assert "mem_limit" in s, name
        assert s["memswap_limit"] == s["mem_limit"], name

def test_limits_are_a_ceiling_under_the_vm_and_peaks_fit_with_room():
    sv = _services()
    # one-shot init containers (restart: "no") have exited by the time Spark runs
    limits = {n: _mib(s["mem_limit"]) for n, s in sv.items()
              if n != "pipeline" and s.get("restart") != "no"}
    # A cap is a ceiling, not a reservation, so the sum may exceed VM minus 1 GiB; it must still be under the VM.
    assert sum(limits.values()) < VM_MIB, sum(limits.values())
    # What actually ran at once must leave 1 GiB for the VM kernel and dockerd.
    assert sum(MEASURED_PEAK_MIB.values()) + SCHEDULER_PEAK_MIB <= VM_MIB - 1024

def test_each_non_scheduler_service_has_40_percent_headroom_over_its_measured_peak():
    sv = _services()
    for name, peak in MEASURED_PEAK_MIB.items():
        assert _mib(sv[name]["mem_limit"]) >= peak * 1.4, name

def test_scheduler_limit_covers_its_measured_peak():
    assert _mib(_services()["airflow-scheduler"]["mem_limit"]) >= SCHEDULER_PEAK_MIB

def test_spark_heap_fits_the_scheduler():
    sv = _services()
    # the image has no .env.example, so check the compose default (.env.example mirrors it)
    heap = re.search(r"SPARK_DRIVER_MEMORY:\s*\$\{SPARK_DRIVER_MEMORY:-(\d+)g\}",
                     (ROOT / "docker-compose.yml").read_text())
    assert int(heap[1]) * 1024 <= _mib(sv["airflow-scheduler"]["mem_limit"]) * 0.7
