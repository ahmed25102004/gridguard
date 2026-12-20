#!/usr/bin/env python3
"""GridGuard network drop simulator (chaos engineering harness).

Injects packet loss (iptables) and latency (tc netem) into the network
namespace of ONE Docker container, so the host operating system is never
touched. Everything that is applied is removed again on exit (normal exit,
exception, Ctrl+C, SIGTERM) and ``clear`` can be re-run at any time to purge
leftovers from a crashed run.

Sub-commands
------------
list       show the available profiles
validate   validate chaos_profiles.json
apply      inject a profile into a container for N seconds, then clean up
clear      remove every rule/qdisc this tool may have created
verify     check that the container namespace is clean
scenario   full lab run (workload + chaos + metrics) -> JSON result
report     render scenario JSON results as the Markdown test report
"""
from __future__ import annotations

import argparse
import atexit
import json
import logging
import shlex
import signal
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

PROFILES_PATH = Path(__file__).with_name("chaos_profiles.json")
CHAIN = "CHAOS_SIM"
MIN_LOSS, MAX_LOSS = 5.0, 50.0
LOG = logging.getLogger("chaos")


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
class ChaosError(Exception):
    """Base error for the chaos harness."""


class ProfileError(ChaosError):
    """A chaos profile is invalid."""


class UnsafeTargetError(ChaosError):
    """Refusing to inject faults because the target is not isolated."""


class CommandFailed(ChaosError):
    def __init__(self, argv: list[str], returncode: int, stderr: str):
        super().__init__(f"command failed ({returncode}): {shlex.join(argv)}: {stderr.strip()}")
        self.argv, self.returncode, self.stderr = argv, returncode, stderr


# --------------------------------------------------------------------------- #
# Profiles
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ChaosProfile:
    name: str
    description: str = ""
    loss_percent: float = 0.0
    delay_ms: int = 0
    jitter_ms: int = 0
    duration_s: float = 20.0
    blackout: bool = False
    direction: str = "both"  # in | out | both
    loss_backend: str = "iptables"  # iptables | netem
    interface: str = "eth0"

    def validate(self) -> "ChaosProfile":
        n = self.name
        if not n or not all(c.isalnum() or c in "_-" for c in n):
            raise ProfileError(f"invalid profile name: {n!r}")
        if self.direction not in {"in", "out", "both"}:
            raise ProfileError(f"{n}: direction must be in|out|both")
        if self.loss_backend not in {"iptables", "netem"}:
            raise ProfileError(f"{n}: loss_backend must be iptables|netem")
        if not self.interface.replace("-", "").replace("_", "").isalnum():
            raise ProfileError(f"{n}: invalid interface {self.interface!r}")
        if not (0 < self.duration_s <= 3600):
            raise ProfileError(f"{n}: duration_s must be in (0, 3600]")
        if not (0 <= self.delay_ms <= 10_000) or not (0 <= self.jitter_ms <= self.delay_ms):
            raise ProfileError(f"{n}: need 0 <= jitter_ms <= delay_ms <= 10000")
        if self.blackout:
            if self.loss_percent != 100:
                raise ProfileError(f"{n}: blackout profiles must have loss_percent=100")
        elif self.loss_percent != 0 and not (MIN_LOSS <= self.loss_percent <= MAX_LOSS):
            raise ProfileError(f"{n}: loss_percent must be 0 or within {MIN_LOSS:g}-{MAX_LOSS:g}")
        return self


def load_profiles(path: Path | str = PROFILES_PATH) -> dict[str, ChaosProfile]:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProfileError(f"cannot read profiles file {path}: {exc}") from exc
    defaults = raw.get("defaults", {})
    out: dict[str, ChaosProfile] = {}
    for name, body in raw.get("profiles", {}).items():
        merged = {**defaults, **body}
        try:
            out[name] = ChaosProfile(name=name, **merged).validate()
        except TypeError as exc:
            raise ProfileError(f"{name}: unknown or missing field ({exc})") from exc
    if not out:
        raise ProfileError("no profiles defined")
    return out


# --------------------------------------------------------------------------- #
# Command execution (always inside one container namespace)
# --------------------------------------------------------------------------- #
@dataclass
class Result:
    returncode: int
    stdout: str = ""
    stderr: str = ""


class CommandRunner:
    """Runs commands inside ``container`` via ``docker exec --user 0``.

    With ``dry_run=True`` nothing is executed; commands are only recorded.
    Without a container (and not dry-run) it refuses to run network commands.
    """

    def __init__(self, container: str | None = None, dry_run: bool = False, timeout: float = 20.0):
        self.container, self.dry_run, self.timeout = container, dry_run, timeout
        self.history: list[list[str]] = []

    def run(self, argv: list[str], check: bool = True) -> Result:
        self.history.append(list(argv))
        if self.dry_run:
            return Result(0)
        if not self.container:
            raise UnsafeTargetError("no target container given; refusing to touch the host network")
        full = ["docker", "exec", "--user", "0", self.container, *argv]
        try:
            proc = subprocess.run(full, capture_output=True, text=True, timeout=self.timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            if check:
                raise CommandFailed(argv, -1, str(exc)) from exc
            return Result(-1, "", str(exc))
        res = Result(proc.returncode, proc.stdout, proc.stderr)
        if check and res.returncode != 0:
            raise CommandFailed(argv, res.returncode, res.stderr)
        return res


def host_docker(args: list[str], timeout: float = 60.0, check: bool = True) -> Result:
    """Run a plain ``docker`` command on the host (never a network-shaping one)."""
    try:
        proc = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        if check:
            raise CommandFailed(["docker", *args], -1, f"docker not available: {exc}") from exc
        return Result(-1, "", f"docker not available: {exc}")
    if check and proc.returncode != 0:
        raise CommandFailed(["docker", *args], proc.returncode, proc.stderr)
    return Result(proc.returncode, proc.stdout, proc.stderr)


def assert_isolated(runner: CommandRunner) -> None:
    """Abort unless the target is a container with its own network namespace."""
    if runner.dry_run:
        return
    if not runner.container:
        raise UnsafeTargetError("no target container given; refusing to touch the host network")
    res = host_docker(
        ["inspect", "-f", "{{.HostConfig.NetworkMode}}|{{.State.Running}}", runner.container],
        check=False,
    )
    if res.returncode != 0:
        raise UnsafeTargetError(f"cannot inspect container {runner.container!r}: {res.stderr.strip()}")
    mode, _, running = res.stdout.strip().partition("|")
    if mode == "host":
        raise UnsafeTargetError(f"{runner.container!r} uses host networking; refusing (would affect the host)")
    if running != "true":
        raise UnsafeTargetError(f"container {runner.container!r} is not running")


# --------------------------------------------------------------------------- #
# Injector
# --------------------------------------------------------------------------- #
class ChaosInjector:
    """Applies a :class:`ChaosProfile` and guarantees cleanup.

    Cleanup runs on ``__exit__``, on ``atexit``, and on SIGINT/SIGTERM. It is
    idempotent and unconditional (it also purges leftovers from older runs).
    """

    def __init__(self, runner: CommandRunner, interface: str = "eth0"):
        self.runner, self.interface = runner, interface
        self.active: ChaosProfile | None = None
        self.notes: list[str] = []
        self._lock = threading.RLock()
        self._old_handlers: dict[int, Any] = {}
        self._atexit_registered = False

    # -- public API ------------------------------------------------------- #
    def apply(self, profile: ChaosProfile) -> None:
        profile.validate()
        with self._lock:
            if self.active:
                raise ChaosError("a profile is already active; call clear() first")
            self.interface = profile.interface
            self.active = profile  # set first so cleanup runs even if apply fails halfway
            try:
                self._purge()  # start from a known-clean state
                loss_in_netem = profile.loss_backend == "netem" and profile.loss_percent > 0
                if profile.delay_ms or loss_in_netem:
                    self._apply_netem(profile, with_loss=loss_in_netem)
                if profile.loss_percent > 0 and not loss_in_netem:
                    self._apply_iptables(profile)
            except BaseException:
                self.clear()
                raise
            LOG.info("applied profile %s", profile.name)

    def clear(self) -> None:
        with self._lock:
            self._purge()
            self.active = None

    def verify_clean(self) -> bool:
        if self.runner.dry_run:
            return True
        qd = self.runner.run(["tc", "qdisc", "show", "dev", self.interface], check=False)
        ipt = self.runner.run(["iptables", "-S"], check=False)
        return (
            "netem" not in qd.stdout
            and CHAIN not in ipt.stdout
            and qd.returncode == 0
            and ipt.returncode == 0
        )

    # -- context manager + signal safety ---------------------------------- #
    def __enter__(self) -> "ChaosInjector":
        if not self._atexit_registered:
            atexit.register(self._safe_clear)
            self._atexit_registered = True
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGTERM):
                self._old_handlers[sig] = signal.signal(sig, self._on_signal)
        return self

    def __exit__(self, *exc: object) -> None:
        self._safe_clear()
        for sig, handler in self._old_handlers.items():
            signal.signal(sig, handler)
        self._old_handlers.clear()
        if self._atexit_registered:
            atexit.unregister(self._safe_clear)
            self._atexit_registered = False

    def _on_signal(self, signum: int, _frame: object) -> None:
        LOG.warning("signal %s received: cleaning up", signum)
        self._safe_clear()
        raise KeyboardInterrupt

    def _safe_clear(self) -> None:
        try:
            self.clear()
        except Exception as exc:  # cleanup must never raise out of atexit
            LOG.error("cleanup error: %s", exc)

    # -- internals -------------------------------------------------------- #
    def _purge(self) -> None:
        r = self.runner
        r.run(["tc", "qdisc", "del", "dev", self.interface, "root"], check=False)
        for chain, flag in (("OUTPUT", "-o"), ("INPUT", "-i")):
            # delete every jump we may have added (loop covers duplicates from crashed runs)
            for _ in range(1 if r.dry_run else 5):
                res = r.run(
                    ["iptables", "-D", chain, "!", flag, "lo", "-j", CHAIN], check=False
                )
                if res.returncode != 0:
                    break
        r.run(["iptables", "-F", CHAIN], check=False)
        r.run(["iptables", "-X", CHAIN], check=False)

    def _apply_netem(self, p: ChaosProfile, with_loss: bool) -> None:
        cmd = ["tc", "qdisc", "replace", "dev", p.interface, "root", "netem"]
        if p.delay_ms:
            cmd += ["delay", f"{p.delay_ms}ms"]
            if p.jitter_ms:
                cmd += [f"{p.jitter_ms}ms", "distribution", "normal"]
        if with_loss:
            cmd += ["loss", f"{p.loss_percent:g}%"]
        self.runner.run(cmd)

    def _apply_iptables(self, p: ChaosProfile) -> None:
        r = self.runner
        r.run(["iptables", "-N", CHAIN])
        if p.blackout or p.loss_percent >= 100:
            drop = ["-j", "DROP"]
        else:
            prob = f"{p.loss_percent / 100:.4f}"
            drop = ["-m", "statistic", "--mode", "random", "--probability", prob, "-j", "DROP"]
        try:
            r.run(["iptables", "-A", CHAIN, *drop])
        except CommandFailed as exc:
            if "statistic" not in shlex.join(drop):
                raise
            # kernel without xt_statistic: fall back to netem loss, keep the same percentage
            note = f"iptables statistic match unavailable ({exc.stderr.strip()}); using netem loss instead"
            LOG.warning(note)
            self.notes.append(note)
            r.run(["iptables", "-F", CHAIN], check=False)
            r.run(["iptables", "-X", CHAIN], check=False)
            self._apply_netem(p, with_loss=True)
            return
        if p.direction in {"out", "both"}:
            r.run(["iptables", "-I", "OUTPUT", "1", "!", "-o", "lo", "-j", CHAIN])
        if p.direction in {"in", "both"}:
            r.run(["iptables", "-I", "INPUT", "1", "!", "-i", "lo", "-j", CHAIN])


# --------------------------------------------------------------------------- #
# Metrics
# --------------------------------------------------------------------------- #
def _round(v: float | None, n: int = 3) -> float | None:
    return None if v is None else round(v, n)


def time_to_reconnect(events: Iterable[dict], cleared_at: float) -> dict[str, float | None]:
    """Time to Reconnect after the fault was removed.

    * ``reconnect_s``: first ``connected`` event after the fault ended
      (``None`` when the client never lost its connection, e.g. at 5% loss).
    * ``first_delivery_s``: first acknowledged delivery after the fault ended.
    """
    after = [e for e in events if e["ts"] >= cleared_at]
    conn = next((e["ts"] for e in after if e["event"] == "connected"), None)
    ack = next((e["ts"] for e in after if e["event"] == "ack"), None)
    return {
        "reconnect_s": _round(None if conn is None else conn - cleared_at),
        "first_delivery_s": _round(None if ack is None else ack - cleared_at),
    }


def compute_metrics(sent_ids: Iterable[str], deliveries: dict[str, int]) -> dict[str, Any]:
    """Data loss and duplicates. ``deliveries`` maps id -> times the server saw it."""
    sent = list(dict.fromkeys(sent_ids))
    sent_set = set(sent)
    got = {i: n for i, n in deliveries.items() if n > 0}
    delivered = [i for i in sent if i in got]
    lost = len(sent) - len(delivered)
    duplicates = sum(n - 1 for i, n in got.items() if i in sent_set and n > 1)
    total = sum(got.get(i, 0) for i in sent)
    return {
        "sent": len(sent),
        "delivered_unique": len(delivered),
        "deliveries_total": total,
        "lost": lost,
        "duplicates": duplicates,
        "data_loss_pct": round(100.0 * lost / len(sent), 3) if sent else 0.0,
        "duplicate_pct": round(100.0 * duplicates / len(sent), 3) if sent else 0.0,
        "zero_loss": lost == 0 and bool(sent),
    }


# --------------------------------------------------------------------------- #
# Lab scenario (Docker): workload + chaos + metrics
# --------------------------------------------------------------------------- #
def _container_time(runner: CommandRunner) -> float:
    return float(runner.run(["date", "+%s.%N"]).stdout.strip())


def run_lab_scenario(
    profile: ChaosProfile,
    client: str = "chaos-client",
    collector: str = "chaos-collector",
    count: int = 300,
    rate: float = 20.0,
    warmup_s: float = 4.0,
    timeout_s: float = 300.0,
    runner: CommandRunner | None = None,
) -> dict[str, Any]:
    runner = runner or CommandRunner(container=client)
    assert_isolated(runner)
    run_id = f"{profile.name}-{int(time.time())}"
    injector = ChaosInjector(runner, profile.interface)
    cmd = [
        "docker", "exec", client, "python", "/app/chaos_workload.py", "client",
        "--run-id", run_id, "--count", str(count), "--rate", str(rate),
    ]
    workload = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    applied_at = cleared_at = 0.0
    try:
        time.sleep(warmup_s)
        with injector:
            injector.apply(profile)
            applied_at = _container_time(runner)
            time.sleep(profile.duration_s)
            injector.clear()
            cleared_at = _container_time(runner)
        out, err = workload.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        workload.kill()
        raise ChaosError("workload did not finish in time (possible data stuck in outbox)")
    finally:
        injector.clear()
        if workload.poll() is None:
            workload.kill()
    if workload.returncode != 0:
        raise ChaosError(f"workload exited with {workload.returncode}: {err[-500:]}")
    summary = json.loads(out.strip().splitlines()[-1])
    ev_raw = host_docker(["exec", client, "cat", f"/data/events-{run_id}.jsonl"]).stdout
    events = [json.loads(line) for line in ev_raw.splitlines() if line.strip()]
    rep = json.loads(
        host_docker(
            ["exec", collector, "python", "/app/chaos_workload.py", "report",
             "--db", "/data/server.db", "--prefix", run_id]
        ).stdout
    )
    mqtt_events = [e for e in events if e.get("source") == "mqtt"]
    sync_events = [e for e in events if e.get("source") == "sync"]
    result = {
        "mode": "docker",
        "profile": asdict(profile),
        "run_id": run_id,
        "applied_at": applied_at,
        "cleared_at": cleared_at,
        "mqtt": {
            **compute_metrics(summary["sent"]["mqtt"], rep["mqtt"]),
            **time_to_reconnect(mqtt_events, cleared_at),
        },
        "sync": {
            **compute_metrics(summary["sent"]["sync"], rep["sync"]),
            **time_to_reconnect(sync_events, cleared_at),
        },
        "client_drained": summary["drained"],
        "sqlite_integrity": summary["integrity"],
        "cleanup_verified": injector.verify_clean(),
        "notes": injector.notes,
    }
    result["passed"] = bool(
        result["mqtt"]["zero_loss"]
        and result["sync"]["zero_loss"]
        and all(result["client_drained"].values())
        and all(v == "ok" for v in result["sqlite_integrity"].values())
        and result["cleanup_verified"]
    )
    return result


# --------------------------------------------------------------------------- #
# Report rendering
# --------------------------------------------------------------------------- #
def _fmt(v: Any) -> str:
    return "n/a" if v is None else (f"{v:g}" if isinstance(v, (int, float)) else str(v))


def render_report(results: list[dict[str, Any]], title: str = "Chaos Test Results") -> str:
    lines = [f"# {title}", ""]
    for mode in ("docker", "in-process"):
        subset = [r for r in results if r.get("mode") == mode]
        if not subset:
            continue
        label = "Docker lab (real tc/iptables)" if mode == "docker" else "In-process fault model"
        lines += [f"## {label}", ""]
        for ch, name in (("mqtt", "MQTT telemetry publishing"), ("sync", "Offline delta sync")):
            lines += [
                f"### {name}", "",
                "| Profile | Loss % | Delay ms | Sent | Delivered | Lost | Duplicates | Loss % (data) | TTR reconnect s | TTR first delivery s |",
                "|---|---|---|---|---|---|---|---|---|---|",
            ]
            for r in subset:
                p, m = r["profile"], r[ch]
                lines.append(
                    f"| {p['name']} | {_fmt(p['loss_percent'])} | {_fmt(p['delay_ms'])} | {m['sent']} | "
                    f"{m['delivered_unique']} | {m['lost']} | {m['duplicates']} | {_fmt(m['data_loss_pct'])} | "
                    f"{_fmt(m.get('reconnect_s'))} | {_fmt(m.get('first_delivery_s'))} |"
                )
            lines.append("")
        lines += ["### Integrity and cleanup", "", "| Profile | Passed | SQLite integrity | Cleanup verified |", "|---|---|---|---|"]
        for r in subset:
            integ = ", ".join(f"{k}={v}" for k, v in r.get("sqlite_integrity", {}).items()) or "n/a"
            lines.append(
                f"| {r['profile']['name']} | {'PASS' if r.get('passed') else 'FAIL'} | {integ} | "
                f"{_fmt(r.get('cleanup_verified'))} |"
            )
        lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _get_profile(name: str, path: str) -> ChaosProfile:
    profiles = load_profiles(path)
    if name not in profiles:
        raise ProfileError(f"unknown profile {name!r}; available: {', '.join(profiles)}")
    return profiles[name]


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profiles", default=str(PROFILES_PATH))
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("validate")
    for name in ("apply", "clear", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--container", default="chaos-client")
        p.add_argument("--interface", default="eth0")
        p.add_argument("--dry-run", action="store_true")
        if name == "apply":
            p.add_argument("--profile", required=True)
            p.add_argument("--duration", type=float, help="override duration_s")
    sc = sub.add_parser("scenario")
    sc.add_argument("--profile", required=True)
    sc.add_argument("--client", default="chaos-client")
    sc.add_argument("--collector", default="chaos-collector")
    sc.add_argument("--count", type=int, default=300)
    sc.add_argument("--rate", type=float, default=20.0)
    sc.add_argument("--out", help="write the JSON result here")
    rp = sub.add_parser("report")
    rp.add_argument("--results", nargs="+", required=True, help="JSON files (one result or a list)")
    rp.add_argument("--out", help="write Markdown here (default: stdout)")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(message)s")
    try:
        if args.cmd == "list":
            for p in load_profiles(args.profiles).values():
                kind = "BLACKOUT" if p.blackout else f"loss={p.loss_percent:g}% delay={p.delay_ms}ms±{p.jitter_ms}ms"
                print(f"{p.name:15} {kind:38} {p.duration_s:g}s  {p.description}")
        elif args.cmd == "validate":
            print(f"OK: {len(load_profiles(args.profiles))} profiles valid")
        elif args.cmd in {"apply", "clear", "verify"}:
            runner = CommandRunner(container=args.container, dry_run=args.dry_run)
            assert_isolated(runner)
            inj = ChaosInjector(runner, args.interface)
            if args.cmd == "clear":
                inj.clear()
                print("cleared" if inj.verify_clean() else "WARNING: namespace still not clean")
            elif args.cmd == "verify":
                clean = inj.verify_clean()
                print("clean" if clean else "NOT clean")
                return 0 if clean else 1
            else:
                prof = _get_profile(args.profile, args.profiles)
                if args.duration:
                    prof = ChaosProfile(**{**asdict(prof), "duration_s": args.duration}).validate()
                with inj:
                    inj.apply(prof)
                    print(f"profile {prof.name} active for {prof.duration_s:g}s (Ctrl+C to stop early)")
                    time.sleep(prof.duration_s)
                print("cleanup done:", "verified clean" if inj.verify_clean() else "NOT clean")
        elif args.cmd == "scenario":
            result = run_lab_scenario(
                _get_profile(args.profile, args.profiles), args.client, args.collector, args.count, args.rate
            )
            text = json.dumps(result, indent=2)
            if args.out:
                Path(args.out).write_text(text, encoding="utf-8")
            print(text)
            return 0 if result["passed"] else 1
        elif args.cmd == "report":
            results: list[dict] = []
            for f in args.results:
                data = json.loads(Path(f).read_text(encoding="utf-8"))
                results.extend(data if isinstance(data, list) else [data])
            md = render_report(results)
            if args.out:
                Path(args.out).write_text(md, encoding="utf-8")
            else:
                print(md)
    except ChaosError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted (cleanup done)", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())