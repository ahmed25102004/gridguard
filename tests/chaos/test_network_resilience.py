"""Chaos / network resilience test suite (Sprint 6).

Tier 1 (always runs, no root, no Docker):
  * profile validation and safe command generation
  * guaranteed cleanup of iptables rules and qdiscs
  * zero data loss for MQTT outbox + delta sync through 5-50 % loss and a blackout
  * SQLite integrity after an abrupt process kill

Tier 2 (``CHAOS_DOCKER=1``): the same checks against the real Docker lab with tc/iptables.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

import chaos_workload as wl
import network_drop_simulator as sim

CHAOS_DIR = Path(__file__).resolve().parents[2] / "security-tools" / "chaos"
PROFILES = sim.load_profiles(CHAOS_DIR / "chaos_profiles.json")
LOSS_PROFILES = [n for n, p in PROFILES.items() if p.loss_percent and not p.blackout]


# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #
class FakeRunner(sim.CommandRunner):
    """Records commands and can fail commands that contain a given word."""

    def __init__(self, fail_on: str | None = None):
        super().__init__(container="fake", dry_run=True)
        self.fail_on = fail_on

    def run(self, argv, check=True):
        self.history.append(list(argv))
        if self.fail_on and self.fail_on in " ".join(argv) and argv[0] != "docker":
            if check:
                raise sim.CommandFailed(argv, 2, f"Couldn't load match `{self.fail_on}'")
            return sim.Result(2, "", "failed")
        return sim.Result(0)


def cmds(runner) -> list[str]:
    return [" ".join(c) for c in runner.history]


# --------------------------------------------------------------------------- #
# Profiles
# --------------------------------------------------------------------------- #
def test_profiles_file_is_valid_and_covers_required_range():
    losses = {p.loss_percent for p in PROFILES.values() if not p.blackout}
    assert {5, 50} <= losses, "profiles must cover the 5% and 50% loss bounds"
    assert any(p.delay_ms > 0 for p in PROFILES.values()), "need a latency profile"
    assert any(p.blackout for p in PROFILES.values()), "need a blackout profile"


@pytest.mark.parametrize("loss", [1, 4.9, 50.1, 75, -3])
def test_loss_outside_5_to_50_is_rejected(loss):
    with pytest.raises(sim.ProfileError):
        sim.ChaosProfile(name="bad", loss_percent=loss).validate()


@pytest.mark.parametrize(
    "kwargs",
    [{"delay_ms": 10, "jitter_ms": 50}, {"direction": "sideways"}, {"duration_s": 0}, {"name": "bad name!"},
     {"loss_backend": "magic"}, {"blackout": True, "loss_percent": 30}],
)
def test_invalid_profile_fields_are_rejected(kwargs):
    base = {"name": "p", "loss_percent": 10}
    with pytest.raises(sim.ProfileError):
        sim.ChaosProfile(**{**base, **kwargs}).validate()


def test_unknown_field_in_json_is_rejected(tmp_path):
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"profiles": {"x": {"loss_percnt": 10}}}))
    with pytest.raises(sim.ProfileError):
        sim.load_profiles(f)


# --------------------------------------------------------------------------- #
# Safety: isolation and cleanup
# --------------------------------------------------------------------------- #
def test_refuses_to_run_without_a_container():
    runner = sim.CommandRunner(container=None, dry_run=False)
    with pytest.raises(sim.UnsafeTargetError):
        runner.run(["tc", "qdisc", "show"])
    with pytest.raises(sim.UnsafeTargetError):
        sim.assert_isolated(runner)


def test_refuses_host_network_container(monkeypatch):
    monkeypatch.setattr(sim, "host_docker", lambda *a, **k: sim.Result(0, "host|true\n"))
    with pytest.raises(sim.UnsafeTargetError, match="host networking"):
        sim.assert_isolated(sim.CommandRunner(container="x"))


def test_accepts_bridge_container(monkeypatch):
    monkeypatch.setattr(sim, "host_docker", lambda *a, **k: sim.Result(0, "chaosnet|true\n"))
    sim.assert_isolated(sim.CommandRunner(container="x"))


def test_iptables_loss_and_netem_latency_commands():
    r = FakeRunner()
    with sim.ChaosInjector(r) as inj:
        inj.apply(PROFILES["mobile_3g"])
    c = cmds(r)
    assert any("tc qdisc replace dev eth0 root netem delay 300ms 100ms distribution normal" in x for x in c)
    assert any("iptables -A CHAOS_SIM -m statistic --mode random --probability 0.1000 -j DROP" in x for x in c)
    assert any("iptables -I OUTPUT 1 ! -o lo -j CHAOS_SIM" in x for x in c)
    assert any("iptables -I INPUT 1 ! -i lo -j CHAOS_SIM" in x for x in c)


def test_blackout_uses_unconditional_drop():
    r = FakeRunner()
    with sim.ChaosInjector(r) as inj:
        inj.apply(PROFILES["grid_blackout"])
    assert any(x.endswith("iptables -A CHAOS_SIM -j DROP") for x in cmds(r))
    assert not any("statistic" in x for x in cmds(r))


def test_cleanup_runs_when_body_raises():
    r = FakeRunner()
    with pytest.raises(RuntimeError):
        with sim.ChaosInjector(r) as inj:
            inj.apply(PROFILES["loss_30"])
            raise RuntimeError("test crashed mid-chaos")
    tail = cmds(r)[-6:]
    assert any("tc qdisc del dev eth0 root" in x for x in tail)
    assert any("iptables -F CHAOS_SIM" in x for x in tail)
    assert any("iptables -X CHAOS_SIM" in x for x in tail)
    assert any("iptables -D OUTPUT" in x for x in tail) and any("iptables -D INPUT" in x for x in tail)


def test_cleanup_runs_when_apply_fails_halfway():
    r = FakeRunner(fail_on="-I OUTPUT")
    inj = sim.ChaosInjector(r)
    with pytest.raises(sim.CommandFailed):
        inj.apply(PROFILES["loss_20"])
    assert inj.active is None
    assert any("iptables -X CHAOS_SIM" in x for x in cmds(r)[-4:])


def test_clear_is_idempotent_and_never_raises():
    r = FakeRunner(fail_on="CHAOS_SIM")  # every iptables cleanup command "fails"
    inj = sim.ChaosInjector(r)
    inj.clear()
    inj.clear()
    inj._safe_clear()


def test_atexit_hook_is_registered_and_removed(monkeypatch):
    registered = []
    monkeypatch.setattr(sim.atexit, "register", lambda f: registered.append(f))
    monkeypatch.setattr(sim.atexit, "unregister", lambda f: registered.remove(f) if f in registered else None)
    with sim.ChaosInjector(FakeRunner()):
        assert len(registered) == 1
    assert registered == []


def test_falls_back_to_netem_when_statistic_match_missing():
    r = FakeRunner(fail_on="statistic")
    with sim.ChaosInjector(r) as inj:
        inj.apply(PROFILES["loss_30"])
        assert inj.notes and "netem" in inj.notes[0]
    assert any("netem loss 30%" in x for x in cmds(r))


def test_netem_backend_option_puts_loss_in_tc():
    p = sim.ChaosProfile(name="n", loss_percent=20, loss_backend="netem").validate()
    r = FakeRunner()
    with sim.ChaosInjector(r) as inj:
        inj.apply(p)
    assert any("netem loss 20%" in x for x in cmds(r))
    assert not any("iptables -A" in x for x in cmds(r))


# --------------------------------------------------------------------------- #
# Metrics
# --------------------------------------------------------------------------- #
def test_metrics_count_loss_and_duplicates():
    m = sim.compute_metrics(["a", "b", "c", "d"], {"a": 1, "b": 3, "c": 1})
    assert (m["sent"], m["delivered_unique"], m["lost"], m["duplicates"]) == (4, 3, 1, 2)
    assert m["data_loss_pct"] == 25.0 and not m["zero_loss"]


def test_metrics_zero_loss():
    assert sim.compute_metrics(["a", "b"], {"a": 1, "b": 2})["zero_loss"] is True


def test_ttr_from_events():
    ev = [{"ts": 10, "event": "disconnected"}, {"ts": 24.5, "event": "connected"}, {"ts": 25.1, "event": "ack"}]
    assert sim.time_to_reconnect(ev, cleared_at=20) == {"reconnect_s": 4.5, "first_delivery_s": 5.1}
    assert sim.time_to_reconnect([], 20) == {"reconnect_s": None, "first_delivery_s": None}


# --------------------------------------------------------------------------- #
# Zero data loss through loss / latency / blackout (in-process fault model)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name", LOSS_PROFILES + ["baseline"])
def test_zero_data_loss_under_packet_loss(name, tmp_path):
    res = wl.run_inprocess_scenario(sim.asdict(PROFILES[name]), count=300, tmpdir=str(tmp_path))
    for ch in ("mqtt", "sync"):
        assert res[ch]["lost"] == 0, f"{name}/{ch} lost data"
        assert res[ch]["delivered_unique"] == 300
    assert res["client_drained"] == {"mqtt": True, "sync": True}
    assert res["passed"]


def test_loss_causes_duplicates_but_never_loss(tmp_path):
    res = wl.run_inprocess_scenario(sim.asdict(PROFILES["loss_50"]), count=300, tmpdir=str(tmp_path))
    assert res["mqtt"]["duplicates"] > 0, "lost acks must cause retries -> duplicates"
    assert res["mqtt"]["lost"] == 0


def test_baseline_has_no_duplicates(tmp_path):
    res = wl.run_inprocess_scenario(sim.asdict(PROFILES["baseline"]), count=100, tmpdir=str(tmp_path))
    assert res["mqtt"]["duplicates"] == 0 and res["sync"]["duplicates"] == 0


def test_blackout_recovers_with_zero_loss_and_measured_ttr(tmp_path):
    res = wl.run_inprocess_scenario(sim.asdict(PROFILES["grid_blackout"]), count=300, tmpdir=str(tmp_path))
    for ch in ("mqtt", "sync"):
        assert res[ch]["lost"] == 0
        ttr = res[ch]["first_delivery_s"]
        assert ttr is not None and 0 <= ttr <= 5.0, f"{ch} took too long to recover: {ttr}"
    assert res["passed"]


def test_loss_is_reproducible_with_same_seed(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    prof = sim.asdict(PROFILES["loss_30"])
    a = wl.run_inprocess_scenario(prof, tmpdir=str(tmp_path / "a"), seed=3)
    b = wl.run_inprocess_scenario(prof, tmpdir=str(tmp_path / "b"), seed=3)
    assert a["mqtt"]["duplicates"] == b["mqtt"]["duplicates"]


def test_server_side_idempotent_apply():
    s = wl.ServerStore()
    changes = [{"change_id": "c1", "record_id": "r", "value": "v"}]
    s.apply_changes(changes)
    s.apply_changes(changes)
    assert s.report()["sync"] == {"c1": 2}


def test_sender_gives_up_cleanly_but_keeps_data_when_link_never_recovers(tmp_path):
    clock = wl.FakeClock()
    link = wl.LossyLink(0, clock, blackout=(0, 10**9))
    server, events = wl.ServerStore(), wl.EventLog(clock=clock.time)
    box = wl.Outbox(str(tmp_path / "o.db"))
    box.enqueue("m1", "{}")
    sender = wl.ReliableSender(box, wl.InProcMqtt(link, server), events, sleep=clock.sleep, clock=clock.time)
    assert sender.drain(deadline_s=30) is False
    assert box.pending_count() == 1, "undelivered message must stay in the outbox, not be dropped"


# --------------------------------------------------------------------------- #
# SQLite integrity after abrupt termination
# --------------------------------------------------------------------------- #
CRASH_SCRIPT = textwrap.dedent(
    """
    import sys
    sys.path.insert(0, {chaos_dir!r})
    import chaos_workload as wl
    kind, path = sys.argv[1], sys.argv[2]
    if kind == "outbox":
        db = wl.Outbox(path)
        write = lambda i: db.enqueue(f"m{{i}}", "x" * 200)
    else:
        db = wl.LocalStore(path)
        write = lambda i: db.write(f"r{{i % 10}}", "y" * 200, f"c{{i}}")
    i = 0
    while True:
        write(i)
        print(i, flush=True)   # printed only AFTER the commit returned
        i += 1
    """
)


@pytest.mark.parametrize("kind", ["outbox", "local_store"])
def test_sqlite_survives_abrupt_kill(kind, tmp_path):
    db_path = str(tmp_path / f"{kind}.db")
    proc = subprocess.Popen(
        [sys.executable, "-c", CRASH_SCRIPT.format(chaos_dir=str(CHAOS_DIR)), kind, db_path],
        stdout=subprocess.PIPE, text=True,
    )
    last = -1
    deadline = time.time() + 20
    while last < 40 and time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            break
        last = int(line)
    proc.kill()  # abrupt termination: no cleanup handlers, no flush
    proc.wait()
    proc.stdout.close()
    assert last >= 40, "writer did not make progress"

    if kind == "outbox":
        db = wl.Outbox(db_path)
        ids = set(db.all_ids())
        assert all(f"m{i}" in ids for i in range(last + 1)), "an acknowledged commit was lost"
    else:
        db = wl.LocalStore(db_path)
        ids = set(db.all_change_ids())
        assert all(f"c{i}" in ids for i in range(last + 1)), "an acknowledged commit was lost"
    assert db.integrity() == "ok"


def test_local_store_write_is_atomic(tmp_path):
    store = wl.LocalStore(str(tmp_path / "l.db"))
    store.write("r1", "v1", "c1")
    store.conn.execute("DROP TABLE change_log")  # force the 2nd statement of the next write to fail
    with pytest.raises(Exception):
        store.write("r1", "v2", "c2")
    value = store.conn.execute("SELECT value FROM records WHERE record_id='r1'").fetchone()[0]
    assert value == "v1", "record changed although its change-log entry failed (not atomic)"


# --------------------------------------------------------------------------- #
# Report rendering
# --------------------------------------------------------------------------- #
def test_report_contains_all_metrics(tmp_path):
    res = wl.run_inprocess_scenario(sim.asdict(PROFILES["loss_30"]), count=50, tmpdir=str(tmp_path))
    md = sim.render_report([res])
    for word in ("loss_30", "Duplicates", "TTR reconnect", "PASS", "MQTT telemetry publishing", "Offline delta sync"):
        assert word in md


# --------------------------------------------------------------------------- #
# Tier 2: real Docker lab (tc + iptables)
# --------------------------------------------------------------------------- #
LAB_ENABLED = os.environ.get("CHAOS_DOCKER") == "1" and shutil.which("docker") is not None
RESULTS_OUT = os.environ.get("CHAOS_RESULTS_OUT")


@pytest.fixture(scope="module")
def lab():
    compose = CHAOS_DIR / "lab" / "docker-compose.chaos.yml"
    base = ["docker", "compose", "-f", str(compose)]
    subprocess.run([*base, "up", "-d", "--build"], check=True)
    time.sleep(8)  # broker + collector startup
    yield
    sim.ChaosInjector(sim.CommandRunner(container="chaos-client")).clear()
    subprocess.run([*base, "down", "-v"], check=False)


@pytest.mark.docker
@pytest.mark.skipif(not LAB_ENABLED, reason="set CHAOS_DOCKER=1 and install Docker to run the real lab")
@pytest.mark.parametrize("name", ["baseline", "loss_5", "loss_30", "loss_50", "mobile_3g", "grid_blackout"])
def test_docker_lab_zero_loss_and_clean_exit(lab, name):
    res = sim.run_lab_scenario(PROFILES[name], count=200, rate=20)
    if RESULTS_OUT:
        out = Path(RESULTS_OUT)
        prev = json.loads(out.read_text()) if out.exists() else []
        out.write_text(json.dumps(prev + [res], indent=2))
    assert res["mqtt"]["lost"] == 0 and res["sync"]["lost"] == 0
    assert all(v == "ok" for v in res["sqlite_integrity"].values())
    assert res["cleanup_verified"], "tc qdisc / iptables rules were left behind"