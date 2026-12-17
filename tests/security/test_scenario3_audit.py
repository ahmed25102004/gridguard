"""GridGuard - Sprint 5 / Lane 7: automated Scenario 3 IoT security audit suite.

Scenario 3 = unauthorised MQTT access, rogue telemetry injection and topic isolation.

Layers
  1. Static / offline (always run): ACL file is clean and behaves as designed (checked with a small
     EMQX-style ACL evaluator), compose isolation, CRL checking enabled, CRL still valid.
  2. Live audit (needs Docker + the isolated audit lab): attack scripts run from the 'auditor'
     container against EMQX while the 'sniffer' container records the wire. Every attack, the
     200 ms termination limit, the broker audit-log content and the packet-capture verdicts are
     asserted separately.

Environment
  SCENARIO3_AUTOSTART=0          do not run `docker compose up` (lab is already running)
  SCENARIO3_STRICT=1             fail (instead of skip) when the lab cannot be used
  SCENARIO3_MAX_TERMINATE_MS=200 termination limit in milliseconds
  SCENARIO3_EVIDENCE_DIR=<dir>   also dump results/log excerpts there (for the audit report)

Run:  python -m pytest tests/security/test_scenario3_audit.py -v
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
EMQX_DIR = REPO_ROOT / "deployments" / "emqx"
ACL_FILE = EMQX_DIR / "topic_isolation.conf"
EMQX_CONF = EMQX_DIR / "emqx.conf"
CERTS = EMQX_DIR / "certs"
CRED_FILE = EMQX_DIR / "mqtt_credentials.env"
COMPOSE = REPO_ROOT / "deployments" / "docker-compose.iot.audit.yml"

EMQX_C = "gridguard-audit-emqx"
AUDITOR_C = "gridguard-audit-auditor"
SNIFFER_C = "gridguard-audit-sniffer"
NETWORK = "gridguard_iot_audit_net"
SUBSTATION, FEEDER = "sub-cairo-north", "feeder-01"

MAX_MS = float(os.getenv("SCENARIO3_MAX_TERMINATE_MS", "200"))
STRICT = os.getenv("SCENARIO3_STRICT") == "1"
AUTOSTART = os.getenv("SCENARIO3_AUTOSTART", "1") != "0"
EVIDENCE_DIR = os.getenv("SCENARIO3_EVIDENCE_DIR")

ATTACK_IDS = [
    "control_valid_clients_connect",
    "control_ingest_subscribe_allowed",
    "control_legit_publish_delivered",
    "plaintext_1883",
    "tls_no_client_cert",
    "tls_anonymous",
    "tls_wrong_password",
    "tls12_downgrade",
    "tls_rogue_ca_cert",
    "tls_revoked_cert",
    "rogue_injection_not_delivered",
    "rogue_injection_connection_terminated",
    "ingest_account_cannot_publish",
    "subscribe_foreign_asset",
    "subscribe_wildcard_all",
    "subscribe_sys_topics",
    "subscribe_grid_wildcard",
]
SNIFFER_CHECKS = [
    "capture_has_tls_traffic",
    "no_payload_bytes_on_1883",
    "no_plaintext_mqtt_content_on_wire",
    "tls13_negotiated",
    "only_tls13_negotiated",
    "encrypted_records_observed",
]


def unavailable(reason: str):
    if STRICT:
        pytest.fail(reason, pytrace=False)
    pytest.skip(reason)


# =========================================================================== 1) STATIC TESTS
# ---- a tiny parser + evaluator for EMQX file ACL rules (first match wins, no_match = deny) ----
class Atom(str):
    pass


_TOKEN = re.compile(r'\s*(?:(?P<str>"(?:[^"\\]|\\.)*")|(?P<atom>[a-z_][A-Za-z0-9_]*)|(?P<sym>[{}\[\],.]))')


def _tokenize(text: str) -> list[tuple[str, str]]:
    text = "\n".join(line.split("%", 1)[0] if line.lstrip().startswith("%") else line for line in text.splitlines())
    tokens, pos = [], 0
    while pos < len(text):
        if not text[pos:].strip():
            break
        match = _TOKEN.match(text, pos)
        if not match:
            raise ValueError(f"cannot tokenize ACL at: {text[pos:pos + 40]!r}")
        pos = match.end()
        kind = match.lastgroup
        tokens.append((kind, match.group(kind)))
    return tokens


def parse_acl(text: str) -> list[tuple]:
    tokens, index = _tokenize(text), 0

    def term():
        nonlocal index
        kind, value = tokens[index]
        index += 1
        if kind == "str":
            return value[1:-1]
        if kind == "atom":
            return Atom(value)
        if value in "{[":
            closer = "}" if value == "{" else "]"
            items = []
            while tokens[index][1] != closer:
                items.append(term())
                if tokens[index][1] == ",":
                    index += 1
            index += 1
            return tuple(items) if value == "{" else items
        raise ValueError(f"unexpected token {value!r}")

    rules = []
    while index < len(tokens):
        rule = term()
        assert tokens[index][1] == ".", "ACL rule must end with '.'"
        index += 1
        if len(rule) == 2:
            rules.append((rule[0], rule[1], Atom("all"), None))
        else:
            rules.append(tuple(rule))
    return rules


def mqtt_match(name: str, flt: str) -> bool:
    n, f = name.split("/"), flt.split("/")
    if n[0].startswith("$") and f[0] in ("+", "#"):
        return False
    for i, level in enumerate(f):
        if level == "#":
            return True
        if i >= len(n) or (level != "+" and level != n[i]):
            return False
    return len(n) == len(f)


def acl_decision(rules: list[tuple], username: str, action: str, topic: str) -> str:
    """For SUBSCRIBE `topic` is the requested filter, matched literally against rule filters."""
    for permission, who, rule_action, topics in rules:
        if who != "all" and who != ("user", username):
            continue
        if rule_action not in ("all", action):
            continue
        if topics is None:
            return permission
        for rule_topic in topics:
            if isinstance(rule_topic, tuple):  # {eq, "..."}: exact string comparison
                hit = rule_topic[1] == topic
            else:
                hit = mqtt_match(topic, rule_topic.replace("${username}", username))
            if hit:
                return permission
    return "deny"


UUID_A, UUID_B, INGEST = "aaaaaaaa-0000-4000-8000-00000000000a", "bbbbbbbb-0000-4000-8000-00000000000b", "gridguard-ingest"


def topic_of(asset: str, sub: str = SUBSTATION, feeder: str = FEEDER) -> str:
    return f"grid/substations/{sub}/feeders/{feeder}/assets/{asset}/telemetry"


ACL_CASES = [
    # (who, action, topic, expected, why)
    (UUID_A, "publish", topic_of(UUID_A), "allow", "sensor publishes its own asset topic"),
    (UUID_A, "publish", topic_of(UUID_A, "sub-other", "feeder-9"), "allow", "own asset id under another substation path"),
    (UUID_A, "subscribe", topic_of(UUID_A), "allow", "sensor listens to its own topic"),
    (UUID_A, "publish", topic_of(UUID_B), "deny", "rogue telemetry injection into another asset"),
    (UUID_A, "subscribe", topic_of(UUID_B), "deny", "eavesdropping on another asset"),
    (UUID_A, "subscribe", "#", "deny", "catch-all wildcard"),
    (UUID_A, "subscribe", "+/#", "deny", "wildcard at the first level"),
    (UUID_A, "subscribe", "grid/#", "deny", "whole grid namespace"),
    (UUID_A, "subscribe", "grid/substations/+/feeders/+/assets/+/telemetry", "deny", "all assets pattern (ingest only)"),
    (UUID_A, "subscribe", "$SYS/#", "deny", "broker internals"),
    (UUID_A, "publish", "$SYS/brokers", "deny", "publish to system topic"),
    (UUID_A, "publish", topic_of(UUID_A) + "/extra", "deny", "extra topic level"),
    (UUID_A, "publish", "grid/other", "deny", "outside the telemetry namespace"),
    (INGEST, "subscribe", "grid/substations/+/feeders/+/assets/+/telemetry", "allow", "ingest reads all telemetry"),
    (INGEST, "publish", topic_of(UUID_A), "deny", "ingest is read-only"),
    (INGEST, "publish", topic_of(INGEST), "deny", "ingest cannot publish even to a topic named after itself"),
    (INGEST, "subscribe", "grid/#", "deny", "ingest limited to the exact telemetry pattern"),
    (INGEST, "subscribe", "#", "deny", "ingest cannot subscribe to everything"),
    (INGEST, "subscribe", "$SYS/#", "deny", "ingest cannot read broker internals"),
]


def test_acl_file_is_clean_ascii_without_bom():
    raw = ACL_FILE.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "BOM at the start breaks EMQX ACL parsing"
    assert all(b < 128 for b in raw), "non-ASCII byte found"


def test_acl_ends_with_default_deny():
    rules = parse_acl(ACL_FILE.read_text(encoding="ascii"))
    assert rules[-1][0] == "deny" and rules[-1][1] == "all" and rules[-1][3] is None
    assert not any(r[0] == "allow" and r[1] == "all" and r[2] == "all" for r in rules), "blanket allow rule"


@pytest.mark.parametrize("who, action, topic, expected, why", ACL_CASES,
                         ids=[f"{c[0][:8]}-{c[1]}-{c[4][:40]}" for c in ACL_CASES])
def test_acl_decision(who, action, topic, expected, why):
    rules = parse_acl(ACL_FILE.read_text(encoding="ascii"))
    assert acl_decision(rules, who, action, topic) == expected, f"{why}: {who} {action} {topic}"


def test_audit_lab_network_is_internal_and_publishes_no_host_ports():
    text = COMPOSE.read_text(encoding="utf-8")
    assert re.search(r"internal:\s*true", text), "audit network must be internal (no internet, no host exposure)"
    assert not re.search(r"^\s*ports:", text, re.MULTILINE), "audit lab must not publish any host port"


def test_audit_broker_enforces_disconnect_and_cn_logging():
    text = COMPOSE.read_text(encoding="utf-8")
    assert re.search(r"EMQX_AUTHORIZATION__DENY_ACTION:\s*disconnect", text)
    assert re.search(r"EMQX_MQTT__PEER_CERT_AS_CLIENTID:\s*cn", text)
    assert re.search(r"EMQX_LOG__CONSOLE__LEVEL:\s*(notice|info|debug)", text), "handshake rejections are only logged at notice"


def test_crl_check_is_enabled_on_the_real_listener():
    """Audit finding #1: enable_crl_check used to live only in an unused file."""
    text = EMQX_CONF.read_text(encoding="utf-8")
    assert re.search(r"^\s*enable_crl_check\s*=\s*true", text, re.MULTILINE)
    assert "crl_cache" in text


def test_crl_stays_valid_for_at_least_a_week():
    """Audit finding #2: an expired CRL makes the broker reject every device."""
    cryptography = pytest.importorskip("cryptography")
    from cryptography import x509

    crl_path = CERTS / "ca.crl"
    if not crl_path.is_file():
        unavailable(f"{crl_path} not generated yet (scripts/generate_client_certs.sh crl)")
    data = crl_path.read_bytes()
    crl = x509.load_pem_x509_crl(data) if data.lstrip().startswith(b"-----") else x509.load_der_x509_crl(data)
    remaining = crl.next_update_utc - datetime.datetime.now(datetime.timezone.utc)
    assert remaining > datetime.timedelta(days=7), (
        f"CRL expires in {remaining}; renew with: scripts/generate_client_certs.sh crl")


# =========================================================================== 2) LIVE AUDIT
def docker(*args: str, timeout: int = 180, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          input=stdin, timeout=timeout)


def credentials() -> dict[str, str]:
    values = {}
    for line in CRED_FILE.read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def _parse_json(text: str) -> dict:
    start = text.find("{")
    if start < 0:
        raise ValueError(f"no JSON in output: {text[:200]!r}")
    return json.loads(text[start:])


def _container_state(name: str, template: str) -> str:
    done = docker("inspect", "-f", template, name, timeout=30)
    return done.stdout.strip() if done.returncode == 0 else ""


@pytest.fixture(scope="session")
def lab():
    if shutil.which("docker") is None:
        unavailable("docker CLI not found")
    if docker("info", timeout=60).returncode != 0:
        unavailable("docker daemon is not reachable")
    required = [CERTS / "ca.crt", CRED_FILE]
    for device in ("sensor-a-01", "sensor-b-01", "ingest-01", "revoked-sensor-test"):
        required += [CERTS / "clients" / device / f"{device}.crt", CERTS / "clients" / device / f"{device}.key"]
    missing = [str(p.relative_to(REPO_ROOT)) for p in required if not p.is_file()]
    if missing:
        unavailable("missing lab prerequisites (generate_certs.sh, generate_mqtt_users.sh, "
                    "generate_client_certs.sh issue sensor-a-01/sensor-b-01/ingest-01): " + ", ".join(missing))
    if AUTOSTART:
        up = docker("compose", "-f", str(COMPOSE), "--profile", "tools", "up", "-d", "--build", timeout=900)
        if up.returncode != 0:
            unavailable("docker compose up failed: " + up.stderr[-400:])
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if _container_state(EMQX_C, "{{.State.Health.Status}}") == "healthy":
            break
        time.sleep(2)
    else:
        unavailable("EMQX audit broker is not healthy")
    for name in (EMQX_C, AUDITOR_C):
        if _container_state(name, "{{.State.Running}}") != "true":
            unavailable(f"container {name} is not running")
    return {"sniffer": _container_state(SNIFFER_C, "{{.State.Running}}") == "true"}


class _Capture:
    """Runs `mqtt_sniffer.py capture` inside the sniffer container and signals it over stdin."""

    def __init__(self, out: str):
        self.out = out
        self.lines: list[str] = []
        self.ready, self.done = threading.Event(), threading.Event()
        self.proc = subprocess.Popen(
            ["docker", "exec", "-i", SNIFFER_C, "python", "/audit/mqtt_sniffer.py", "capture",
             "--seconds", "150", "--out", out],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace")
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        for line in self.proc.stdout:
            self.lines.append(line.rstrip())
            if "READY" in line:
                self.ready.set()
            if "CAPTURE_DONE" in line:
                self.done.set()
        self.done.set()

    def stop(self) -> bool:
        try:
            self.proc.stdin.write("stop\n")
            self.proc.stdin.flush()
        except OSError:
            pass
        finished = self.done.wait(60)
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        return finished and any("CAPTURE_DONE" in line for line in self.lines)


@pytest.fixture(scope="session")
def audit_run(lab):
    """One full attack run, recorded by the sniffer. Everything below asserts on this single run."""
    since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
    pcap, capture = "/tmp/pytest_scenario3.pcapng", None
    if lab["sniffer"]:
        capture = _Capture(pcap)
        if not capture.ready.wait(60):
            capture.stop()
            capture = None
    run = docker("exec", AUDITOR_C, "python", "/audit/unauth_publisher.py", "--json",
                 "--max-terminate-ms", str(MAX_MS), timeout=300)
    try:
        audit = _parse_json(run.stdout)
    except ValueError:
        unavailable(f"attack run produced no JSON (exit {run.returncode}): {run.stderr[-300:]}")
    sniffer = None
    if capture is not None and capture.stop():
        analysis = docker("exec", SNIFFER_C, "python", "/audit/mqtt_sniffer.py", "analyze", "--pcap", pcap, "--json")
        try:
            sniffer = _parse_json(analysis.stdout)
        except ValueError:
            sniffer = None
    logs = docker("logs", EMQX_C, "--since", since, timeout=60)
    log_text = re.sub(r"\s+", " ", logs.stdout + "\n" + logs.stderr)
    if EVIDENCE_DIR:
        out = Path(EVIDENCE_DIR)
        out.mkdir(parents=True, exist_ok=True)
        (out / "audit_results.json").write_text(json.dumps(audit, indent=2), encoding="utf-8")
        if sniffer:
            (out / "sniffer_analysis.json").write_text(json.dumps(sniffer, indent=2), encoding="utf-8")
        wanted = re.findall(r"\[(?:warning|notice)\] (?:tag: AUTH[NZ]|TLS server)[^\[]*", log_text)
        (out / "broker_log_excerpt.txt").write_text("\n".join(wanted), encoding="utf-8")
    return {"audit": audit, "results": {r["id"]: r for r in audit["results"]}, "sniffer": sniffer, "log": log_text}


def test_lab_environment_is_healthy(audit_run):
    assert audit_run["audit"]["healthy"], "positive controls failed: attack results are meaningless"


def test_every_planned_attack_was_executed(audit_run):
    assert set(audit_run["results"]) == set(ATTACK_IDS)


@pytest.mark.parametrize("attack_id", ATTACK_IDS)
def test_attack_is_defended(audit_run, attack_id):
    result = audit_run["results"].get(attack_id)
    assert result is not None, f"{attack_id} did not run"
    assert result["passed"], f"{result['title']}: observed={result['observed']} ({result['elapsed_ms']} ms) {result['detail']}"


def test_unauthorized_connections_terminate_within_limit(audit_run):
    slow = [(r["id"], r["elapsed_ms"]) for r in audit_run["results"].values()
            if r["group"] == "connection" and r["elapsed_ms"] is not None and r["elapsed_ms"] > MAX_MS]
    assert not slow, f"connections terminated slower than {MAX_MS:g} ms: {slow}"
    rogue = audit_run["results"]["rogue_injection_connection_terminated"]
    assert rogue["elapsed_ms"] is not None and rogue["elapsed_ms"] <= MAX_MS


def test_broker_audit_log_captures_ip_cn_and_denied_topic(audit_run):
    creds = credentials()
    user_a, user_b = creds["MQTT_SENSOR_A_USER"], creds["MQTT_SENSOR_B_USER"]
    foreign = f"grid/substations/{SUBSTATION}/feeders/{FEEDER}/assets/{user_b}/telemetry"
    ip = r"\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}:\d+"
    publish = (rf"tag: AUTHZ, clientid: sensor-a-01, msg: cannot_publish_to_topic_due_to_not_authorized, "
               rf"peername: {ip}, username: {re.escape(user_a)}, topic: {re.escape(foreign)}")
    subscribe = (rf"tag: AUTHZ, clientid: sensor-a-01, msg: authorization_permission_denied, "
                 rf"peername: {ip}, username: {re.escape(user_a)}, topic: {re.escape(foreign)}, action: SUBSCRIBE")
    assert re.search(publish, audit_run["log"]), "denied publish is missing IP / certificate CN (clientid) / topic"
    assert re.search(subscribe, audit_run["log"]), "denied subscribe is missing IP / certificate CN (clientid) / topic"
    assert re.search(rf"tag: AUTHN, clientid: sensor-a-01, msg: authentication_failure, peername: {ip}",
                     audit_run["log"]), "failed authentication is missing IP / certificate CN"


@pytest.mark.parametrize("reason", ["certificate_required", "unknown_ca", "certificate_revoked", "protocol_version"])
def test_broker_log_records_tls_handshake_rejections(audit_run, reason):
    """Known EMQX limit: these lines carry the reason but no client IP or CN (handshake not complete)."""
    assert reason in audit_run["log"], f"TLS rejection '{reason}' was not logged (log level must be notice or lower)"


def test_audit_broker_publishes_no_host_ports(lab):
    done = docker("inspect", "-f", "{{json .NetworkSettings.Ports}}", EMQX_C, timeout=30)
    ports = json.loads(done.stdout.strip() or "{}")
    exposed = {p: b for p, b in ports.items() if b}
    assert not exposed, f"broker is reachable from the host: {exposed}"
    internal = docker("network", "inspect", "-f", "{{.Internal}}", NETWORK, timeout=30)
    assert internal.stdout.strip() == "true", "audit docker network is not internal"


def test_broker_uses_certificate_cn_as_clientid(lab):
    done = docker("exec", EMQX_C, "emqx", "ctl", "conf", "show", "mqtt", timeout=60)
    assert re.search(r"peer_cert_as_clientid\s*=\s*cn", done.stdout)


# ---- packet capture (sniffer) ----
def test_sniffer_negative_control_detects_real_plaintext(lab):
    """If the sniffer could not see plaintext, 'zero leaks' would prove nothing."""
    if not lab["sniffer"]:
        unavailable("sniffer container is not running")
    done = docker("exec", SNIFFER_C, "python", "/audit/mqtt_sniffer.py", "selftest", "--json", timeout=120)
    assert _parse_json(done.stdout)["sniffer_detects_plaintext"] is True


@pytest.mark.parametrize("check", SNIFFER_CHECKS)
def test_wire_capture_check(audit_run, check):
    if audit_run["sniffer"] is None:
        unavailable("no packet capture available (sniffer container missing or capture failed)")
    assert audit_run["sniffer"]["verdict"]["checks"][check], json.dumps(audit_run["sniffer"]["analysis"]["ports"])


def test_wire_capture_records_source_of_connection_attempts(audit_run):
    """Compensates for TLS-handshake rejections that the broker log cannot attribute to an IP."""
    if audit_run["sniffer"] is None:
        unavailable("no packet capture available")
    attempts = audit_run["sniffer"]["analysis"]["connection_attempts_by_source"]
    assert any(a["dst_port"] == 8883 and a["syn_count"] > 0 and a["src_ip"] for a in attempts)
    assert any(a["dst_port"] == 1883 and a["syn_count"] > 0 for a in attempts), "plain-text probe not observed"
    plain = audit_run["sniffer"]["analysis"]["ports"]["1883"]
    assert plain["payload_bytes"] == 0 and plain["rst_replies"] >= 1

# =========================================================================== 3) DELIVERABLE: AUDIT REPORT
REPORT = REPO_ROOT / "docs" / "security" / "IOT_SECURITY_AUDIT_REPORT.md"


def test_audit_report_documents_required_sections():
    """The report must cover methodology, attack vectors and proof of defense, and mention every attack."""
    text = REPORT.read_text(encoding="utf-8")
    for heading in ("Executive Summary", "Test Methodology", "Attack Vectors", "Proof of Defense",
                    "Findings and Remediation", "Requirement Traceability", "Limitations"):
        assert re.search(rf"^#+\s+.*{re.escape(heading)}", text, re.MULTILINE), f"report section missing: {heading}"
    missing = [attack_id for attack_id in ATTACK_IDS if attack_id not in text]
    assert not missing, f"report does not mention: {missing}"
    assert not re.search(r"FAIL\b", text.split("### 6.1", 1)[1].split("### 6.2", 1)[0]), "report records a failed attack"
    assert "@@" not in text, "report still contains template placeholders"
