import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
VM_MIB = 7.6 * 1024  # 8 GB Docker Desktop VM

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

def test_limits_fit_the_vm_and_spark_heap_fits_the_scheduler():
    sv = _services()
    # one-shot init containers (restart: "no") have exited by the time Spark runs
    total = sum(_mib(s["mem_limit"]) for n, s in sv.items()
                if n != "pipeline" and s.get("restart") != "no")
    assert total <= VM_MIB - 1024, total  # leave 1 GiB for the VM kernel and dockerd
    # the image has no .env.example, so check the compose default (.env.example mirrors it)
    heap = re.search(r"SPARK_DRIVER_MEMORY:\s*\$\{SPARK_DRIVER_MEMORY:-(\d+)g\}",
                     (ROOT / "docker-compose.yml").read_text())
    assert int(heap[1]) * 1024 <= _mib(sv["airflow-scheduler"]["mem_limit"]) * 0.7
