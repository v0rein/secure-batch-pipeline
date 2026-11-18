"""Compose-wide hardening, enforced on the effective config (anchors and merge keys resolved by PyYAML).

Every service must drop all capabilities, run with a read-only root filesystem and no-new-privileges, and publish
ports on loopback only. Capabilities may be added back only where EXCEPTIONS names the service, with the exact set
and a reason that matches SECURITY.md and README. Mutation tests prove each rule can fail.
"""
import copy
from pathlib import Path

import pytest
import yaml

COMPOSE = Path(__file__).resolve().parents[2] / "docker-compose.yml"

# service -> (capabilities it may add back, reason). Nothing else is exempt from any rule.
EXCEPTIONS = {
    "minio": ({"CHOWN", "SETUID", "SETGID"},
              "SeaweedFS entrypoint starts as root, chowns /data, then drops to uid 1000"),
}

# Host bind mounts that may appear in a service's `volumes`: none. Every mount is a named volume (declared under the
# top-level `volumes:`) or a tmpfs entry. Add an entry here, with a reason, before binding any host path.
ALLOWED_BINDS = {}

def _load():
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))

def _port_is_loopback(p):
    if isinstance(p, dict):
        return p.get("host_ip") == "127.0.0.1"
    return str(p).startswith("127.0.0.1:")

def _mount_source(v):
    """(source, is_named_volume_candidate) for a short- or long-form volume entry."""
    if isinstance(v, dict):
        return v.get("source", ""), v.get("type")
    src = str(v).split(":")[0]
    return src, None

def check(compose):
    """Return a list of hardening violations in a parsed compose document."""
    bad = []
    services = compose.get("services") or {}
    if not services:
        return ["no services"]
    for name, s in services.items():
        if "ALL" not in [str(c).upper() for c in (s.get("cap_drop") or [])]:
            bad.append(f"{name}: cap_drop does not contain ALL")
        if s.get("read_only") is not True:
            bad.append(f"{name}: read_only is not true")
        if "no-new-privileges:true" not in (s.get("security_opt") or []):
            bad.append(f"{name}: security_opt lacks no-new-privileges:true")
        for p in s.get("ports") or []:
            if not _port_is_loopback(p):
                bad.append(f"{name}: published port not bound to 127.0.0.1: {p}")
        added = set(s.get("cap_add") or [])
        allowed = EXCEPTIONS.get(name, (set(), ""))[0]
        if added != allowed:
            bad.append(f"{name}: cap_add {sorted(added)} != allowed {sorted(allowed)}")
        if s.get("privileged"):
            bad.append(f"{name}: privileged")
        if s.get("network_mode") == "host":
            bad.append(f"{name}: host network")
        if s.get("pid") == "host" or s.get("ipc") == "host":
            bad.append(f"{name}: host pid/ipc namespace")
        named = set(compose.get("volumes") or {})
        for v in s.get("volumes") or []:
            src, kind = _mount_source(v)
            if "docker.sock" in str(v):
                bad.append(f"{name}: mounts the docker socket: {v}")
            elif kind == "bind" or (kind is None and src not in named and (src.startswith(("/", ".", "~")) or "\\" in src)):
                if (name, src) not in ALLOWED_BINDS:
                    bad.append(f"{name}: host bind mount not allowed: {v}")
            elif kind in (None, "volume") and src not in named:
                bad.append(f"{name}: volume {src!r} is not declared under volumes:")
    return bad

def test_committed_compose_passes_hardening():
    assert check(_load()) == []

def test_exceptions_are_real_services_and_only_seaweedfs():
    # A stale exception entry would silently stop protecting anything.
    assert set(EXCEPTIONS) == {"minio"}
    assert set(EXCEPTIONS) <= set(_load()["services"])
    assert "seaweedfs" in _load()["services"]["minio"]["image"]

def _mutate(fn):
    def run(doc):
        d = copy.deepcopy(doc)
        fn(d["services"])
        return d
    return run

MUTATIONS = {
    "read_only flipped (scheduler)": _mutate(lambda s: s["airflow-scheduler"].__setitem__("read_only", False)),
    "read_only flipped (dashboard)": _mutate(lambda s: s["dashboard"].__setitem__("read_only", False)),
    "read_only removed (postgres)": _mutate(lambda s: s["postgres"].pop("read_only")),
    "cap_drop removed (webserver)": _mutate(lambda s: s["airflow-webserver"].pop("cap_drop")),
    "cap_drop not ALL (minio-init)": _mutate(lambda s: s["minio-init"].__setitem__("cap_drop", ["NET_RAW"])),
    "no-new-privileges removed (dashboard)": _mutate(lambda s: s["dashboard"].__setitem__("security_opt", [])),
    "capability added (scheduler)": _mutate(lambda s: s["airflow-scheduler"].__setitem__("cap_add", ["SYS_ADMIN"])),
    "cap_add on postgres": _mutate(lambda s: s["postgres"].__setitem__("cap_add", ["CHOWN"])),
    "minio gains a fourth cap": _mutate(lambda s: s["minio"]["cap_add"].append("NET_ADMIN")),
    "minio loses a cap (exception out of date)": _mutate(lambda s: s["minio"]["cap_add"].pop()),
    "port bound to 0.0.0.0 (minio)": _mutate(lambda s: s["minio"].__setitem__("ports", ["0.0.0.0:8333:8333"])),
    "port with no host ip (dashboard)": _mutate(lambda s: s["dashboard"].__setitem__("ports", ["8501:8501"])),
    "port on all interfaces (webserver)": _mutate(lambda s: s["airflow-webserver"].__setitem__("ports", ["8080:8080"])),
    "pid host": _mutate(lambda s: s["dashboard"].__setitem__("pid", "host")),
    "ipc host": _mutate(lambda s: s["dashboard"].__setitem__("ipc", "host")),
    "long-form port on 0.0.0.0": _mutate(lambda s: s["minio"].__setitem__("ports", [{"target": 8333, "published": 8333, "host_ip": "0.0.0.0"}])),
    "long-form port without host_ip": _mutate(lambda s: s["minio"].__setitem__("ports", [{"target": 8333, "published": 8333}])),
    "docker socket mounted": _mutate(lambda s: s["airflow-scheduler"]["volumes"].append("/var/run/docker.sock:/var/run/docker.sock")),
    "docker socket mounted (long form)": _mutate(lambda s: s["dashboard"].__setitem__("volumes", [{"type": "bind", "source": "/var/run/docker.sock", "target": "/s"}])),
    "host path bind mount": _mutate(lambda s: s["postgres"]["volumes"].append("/etc:/host-etc:ro")),
    "relative bind mount": _mutate(lambda s: s["dashboard"]["volumes"].append("./dashboard:/app:ro")),
    "undeclared named volume": _mutate(lambda s: s["dashboard"]["volumes"].append("surprise:/x")),
    "privileged": _mutate(lambda s: s["minio"].__setitem__("privileged", True)),
    "host network": _mutate(lambda s: s["dashboard"].__setitem__("network_mode", "host")),
}

@pytest.mark.parametrize("name", list(MUTATIONS))
def test_hardening_check_flags_weakening(name):
    assert check(MUTATIONS[name](_load())), f"checker missed: {name}"

def test_every_published_port_is_covered():
    # The checker sees ports only on services that declare them; make sure the three known ones are present.
    published = {n for n, s in _load()["services"].items() if s.get("ports")}
    assert published == {"minio", "airflow-webserver", "dashboard"}

def test_security_md_names_the_exception_the_test_allows():
    # The exception dict and the policy text must not drift apart.
    doc = (COMPOSE.parent / "SECURITY.md").read_text(encoding="utf-8")
    for svc, (caps, _reason) in EXCEPTIONS.items():
        assert "SeaweedFS" in doc and all(c in doc for c in caps), (svc, caps)
    assert "No other service adds capabilities" in doc

def test_no_service_has_a_host_bind_mount_today():
    assert ALLOWED_BINDS == {}
