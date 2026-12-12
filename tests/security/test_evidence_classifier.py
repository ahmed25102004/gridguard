"""Automated tests for the Sprint 5 rule-based evidence classifier.

Covers: rule file validation, every rule family (ZAP, Bandit, Trivy), the
High/Critical safety guard, evidence payloads, robustness, speed, database
storage and a 100-finding benchmark scored by ClassificationEvaluator.
"""
from __future__ import annotations

import html
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
CLASSIFIER_DIR = ROOT / "security-tools" / "classifier"
for _path in (ROOT, CLASSIFIER_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import evidence_classifier as ec  # noqa: E402

XSS_TOKEN = "<script>alert(1)</script>"
XSS_ENCODED = html.escape(XSS_TOKEN)


# ---------------------------------------------------------------------------
# Finding builders
# ---------------------------------------------------------------------------
def _zap(rule_id, severity, status, content_type, body, attack=XSS_TOKEN):
    finding = {
        "tool": "zap",
        "scanner_rule_id": rule_id,
        "title": f"ZAP alert {rule_id}",
        "url": "http://grid.local/api/item?id=1",
        "http_status": status,
        "content_type": content_type,
        "response_body": body,
        "attack": attack,
    }
    if severity is not None:
        finding["severity"] = severity
    return finding


def _bandit(test_id, severity, confidence, path, nosec=None):
    finding = {
        "tool": "bandit",
        "test_id": test_id,
        "issue_severity": severity,
        "issue_confidence": confidence,
        "filename": path,
        "title": f"Bandit {test_id}",
    }
    if nosec is not None:
        finding["nosec_annotated"] = nosec
    return finding


def _trivy(cve, package, severity, scope, fixed="2.0.0", **extra):
    finding = {
        "tool": "trivy",
        "VulnerabilityID": cve,
        "PkgName": package,
        "InstalledVersion": "1.0.0",
        "Severity": severity,
        "dependency_scope": scope,
        "title": f"{cve} in {package}",
    }
    if fixed:
        finding["FixedVersion"] = fixed
    finding.update(extra)
    return finding


# ---------------------------------------------------------------------------
# Benchmark: 100 historical scanner findings with known correct labels
# ---------------------------------------------------------------------------
def _build_benchmark():
    items = []
    counters = {}

    def add(label, expected, finding):
        counters[label] = counters.get(label, 0) + 1
        items.append({"id": f"{label}-{counters[label]:02d}", "expected": expected, "finding": finding})

    # --- ZAP confirmed (16) ---
    for severity in ["Medium", "High", "Medium", "High", "Medium", "High"]:
        add("ZAP-XSS-CF", "confirmed",
            _zap("40012", severity, 200, "text/html; charset=utf-8",
                 f"<html><body>Results for {XSS_TOKEN}</body></html>"))
    sql_bodies = [
        "You have an error in your SQL syntax; check the manual",
        "sqlite3.OperationalError: unrecognized token",
        'ERROR: syntax error at or near "\'" LINE 1',
        "Unclosed quotation mark after the character string",
    ]
    for severity, body in zip(["High", "Critical", "High", "Critical"], sql_bodies):
        add("ZAP-SQLI-CF", "confirmed", _zap("40018", severity, 500, "text/html", body, attack="' OR '1'='1"))
    path_bodies = [
        "root:x:0:0:root:/root:/bin/bash\ndaemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin",
        "root:*:0:0:System Administrator:/var/root:/bin/sh",
        "[boot loader]\ntimeout=30\n[operating systems]",
    ]
    for body in path_bodies:
        add("ZAP-PATH-CF", "confirmed", _zap("6", "High", 200, "text/plain", body, attack="../../../../etc/passwd"))
    trace_bodies = [
        'Traceback (most recent call last):\n  File "/app/main.py", line 10, in handler\nValueError: bad',
        "java.lang.NullPointerException\n\tat com.grid.Api.handle(Api.java:42)",
        'Exception in thread "main" java.lang.RuntimeException: boom',
    ]
    for body in trace_bodies:
        add("ZAP-TRACE-CF", "confirmed", _zap("90022", "Medium", 500, "text/html", body, attack="x"))

    # --- ZAP false positives (17) ---
    rule_cycle = ["40012", "40018", "40012", "6", "40012"]
    for rule_id, severity, status in zip(rule_cycle, ["Medium", "Low", "Medium", "Low", "Medium"],
                                         [404, 404, 410, 404, 410]):
        add("ZAP-404-FP", "false_positive", _zap(rule_id, severity, status, "text/html", "Not Found"))
    inert = [
        ("application/json", json.dumps({"query": XSS_TOKEN})),
        ("text/plain; charset=utf-8", f"you sent: {XSS_TOKEN}"),
        ("application/json; charset=utf-8", json.dumps({"echo": XSS_TOKEN})),
        ("text/plain", XSS_TOKEN),
    ]
    for content_type, body in inert:
        add("ZAP-INERT-FP", "false_positive", _zap("40012", "Medium", 200, content_type, body))
    for severity in ["Medium", "Low", "Medium", "Low"]:
        add("ZAP-ENC-FP", "false_positive",
            _zap("40012", severity, 200, "text/html", f"<p>You searched for {XSS_ENCODED}</p>"))
    for severity in ["Low", "Medium", "Low", "Medium"]:
        add("ZAP-NOREFLECT-FP", "false_positive", _zap("40012", severity, 200, "text/html", "<p>No results</p>"))

    # --- ZAP unverified (12) ---
    for _ in range(4):
        add("ZAP-SQLI-UV", "unverified", _zap("40018", "Medium", 200, "text/html", "<p>OK</p>", attack="' OR 1=1--"))
    for severity in ["High", "Critical", "High", "Critical"]:
        add("ZAP-GUARD-404", "unverified", _zap("40012", severity, 404, "text/html", "Not Found"))
    for severity in ["High", "Critical"]:
        add("ZAP-GUARD-NOREFLECT", "unverified", _zap("40012", severity, 200, "text/html", "<p>No results</p>"))
    add("ZAP-GUARD-NOSEV", "unverified", _zap("40012", None, 404, "text/html", "Not Found"))
    add("ZAP-GUARD-UNKNOWN", "unverified", _zap("40012", "Unknown", 404, "text/html", "Not Found"))

    # --- Bandit confirmed (9) ---
    test_ids = ["B608", "B602", "B105", "B307", "B324", "B506", "B301", "B501", "B104"]
    for index, test_id in enumerate(test_ids):
        severity = "HIGH" if index % 2 == 0 else "MEDIUM"
        add("BAN-CF", "confirmed", _bandit(test_id, severity, "HIGH", f"backend/src/services/mod{index}.py"))

    # --- Bandit false positives (9) ---
    test_cases = [
        ("B101", "LOW", "HIGH", "tests/test_auth.py"),
        ("B105", "LOW", "MEDIUM", "tests\\unit\\test_models.py"),
        ("B106", "MEDIUM", "HIGH", "backend/tests/test_api.py"),
        ("B311", "LOW", "HIGH", "tests/security/test_x.py"),
        ("B101", "MEDIUM", "MEDIUM", "src/test_helpers.py"),
        ("B105", "LOW", "HIGH", "pkg/foo_test.py"),
    ]
    for test_id, severity, confidence, path in test_cases:
        add("BAN-TEST-FP", "false_positive", _bandit(test_id, severity, confidence, path))
    for test_id in ["B311", "B101", "B311"]:
        add("BAN-NOSEC-FP", "false_positive", _bandit(test_id, "LOW", "MEDIUM", "backend/src/utils/rand.py", nosec=True))

    # --- Bandit unverified (6) ---
    for test_id, confidence in [("B608", "LOW"), ("B602", "MEDIUM"), ("B307", "LOW"), ("B324", "MEDIUM")]:
        add("BAN-UV", "unverified", _bandit(test_id, "MEDIUM", confidence, "backend/src/services/report.py"))
    for test_id in ["B602", "B307"]:
        add("BAN-TEST-HIGH-UV", "unverified", _bandit(test_id, "HIGH", "HIGH", "tests/test_exec.py"))

    # --- Trivy confirmed (7) ---
    packages = ["cryptography", "requests", "urllib3", "pillow", "jinja2", "pyyaml", "sqlalchemy"]
    for index, package in enumerate(packages):
        severity = "HIGH" if index % 2 == 0 else "CRITICAL"
        add("TRV-CF", "confirmed", _trivy(f"CVE-2024-10{index:02d}", package, severity, "runtime"))

    # --- Trivy false positives (6) ---
    for severity in ["MEDIUM", "LOW", "MEDIUM"]:
        add("TRV-VEX-FP", "false_positive", _trivy("CVE-2023-2001", "openssl", severity, "runtime", vex_status="not_affected"))
    for severity in ["LOW", "MEDIUM", "MEDIUM"]:
        add("TRV-DEV-FP", "false_positive", _trivy("CVE-2023-2002", "pytest-plugin", severity, "dev"))

    # --- Trivy unverified (9) ---
    for severity in ["HIGH", "CRITICAL", "HIGH"]:
        add("TRV-NOFIX-UV", "unverified", _trivy("CVE-2024-3001", "libxml2", severity, "runtime", fixed=None))
    for severity in ["MEDIUM", "MEDIUM", "LOW"]:
        add("TRV-MED-UV", "unverified", _trivy("CVE-2024-3002", "zlib", severity, "runtime"))
    for severity in ["HIGH", "CRITICAL"]:
        add("TRV-VEX-GUARD", "unverified", _trivy("CVE-2024-3003", "openssl", severity, "runtime", vex_status="not_affected"))
    add("TRV-DEV-HIGH-UV", "unverified", _trivy("CVE-2024-3004", "webpack-tool", "HIGH", "dev"))

    # --- Resolved (9) ---
    for severity in ["High", "Medium", "Critical"]:
        finding = _zap("40012", severity, 200, "text/html", f"<p>{XSS_TOKEN}</p>")
        finding.update(rescan_performed=True, rescan_detected=False)
        add("RES-ZAP", "resolved", finding)
    for severity, test_id in [("HIGH", "B608"), ("MEDIUM", "B602")]:
        finding = _bandit(test_id, severity, "HIGH", "backend/src/db.py")
        finding.update(rescan_performed=True, rescan_detected=False)
        add("RES-BANDIT", "resolved", finding)
    for severity in ["HIGH", "CRITICAL"]:
        finding = _trivy("CVE-2024-4001", "paramiko", severity, "runtime")
        finding.update(rescan_performed=True, rescan_detected=False)
        add("RES-TRIVY", "resolved", finding)
    for severity in ["HIGH", "MEDIUM"]:
        add("RES-VEX", "resolved", _trivy("CVE-2024-4002", "flask", severity, "runtime", vex_status="fixed"))

    return items


BENCHMARK = _build_benchmark()


@pytest.fixture(scope="module")
def classifier():
    return ec.EvidenceClassifier()


# ---------------------------------------------------------------------------
# 1) Rule file
# ---------------------------------------------------------------------------
def test_rule_file_is_valid(classifier):
    ids = [rule["id"] for rule in classifier.rules]
    assert len(ids) == len(set(ids))
    assert len(ids) >= 10
    assert classifier.rules[-1]["id"] == classifier.config["default_rule_id"]
    for rule in classifier.rules:
        assert rule["explanation"].strip()
        assert rule["classification"] in classifier.config["classifications"]


def test_unknown_operator_is_rejected(tmp_path):
    config = json.loads(ec.DEFAULT_RULES_PATH.read_text(encoding="utf-8"))
    config["rules"][0]["conditions"]["all"].append({"field": "severity", "op": "bogus"})
    bad = tmp_path / "bad_rules.json"
    bad.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError):
        ec.EvidenceClassifier(bad)


def test_rule_file_without_default_rule_is_rejected(tmp_path):
    config = json.loads(ec.DEFAULT_RULES_PATH.read_text(encoding="utf-8"))
    config["rules"] = [r for r in config["rules"] if r["id"] != config["default_rule_id"]]
    bad = tmp_path / "no_default.json"
    bad.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError):
        ec.EvidenceClassifier(bad)


# ---------------------------------------------------------------------------
# 2) Individual rules
# ---------------------------------------------------------------------------
def test_standard_404_xss_alert_is_false_positive(classifier):
    result = classifier.classify(_zap("40012", "Medium", 404, "text/html", "Not Found"))
    assert result.classification == "false_positive"
    assert result.rule_id == "ZAP-FP-001"
    assert "404" in result.explanation


def test_inert_json_reflection_is_false_positive(classifier):
    result = classifier.classify(_zap("40012", "Medium", 200, "application/json", json.dumps({"q": XSS_TOKEN})))
    assert result.classification == "false_positive"
    assert result.rule_id == "ZAP-FP-002"


def test_html_encoded_reflection_is_false_positive(classifier):
    result = classifier.classify(_zap("40012", "Low", 200, "text/html", f"<p>{XSS_ENCODED}</p>"))
    assert result.classification == "false_positive"
    assert result.rule_id == "ZAP-FP-003"


def test_real_reflected_xss_is_confirmed(classifier):
    result = classifier.classify(_zap("40012", "High", 200, "text/html", f"<p>{XSS_TOKEN}</p>"))
    assert result.classification == "confirmed"
    assert result.rule_id == "ZAP-CF-001"


def test_sql_error_in_response_confirms_sqli(classifier):
    finding = _zap("40018", "High", 500, "text/html", "You have an error in your SQL syntax", attack="'")
    result = classifier.classify(finding)
    assert result.classification == "confirmed"
    assert result.rule_id == "ZAP-CF-002"


def test_stack_trace_in_server_error_is_confirmed(classifier):
    body = 'Traceback (most recent call last):\n  File "/app/x.py", line 3, in f'
    result = classifier.classify(_zap("90022", "Medium", 500, "text/html", body, attack="x"))
    assert result.classification == "confirmed"
    assert result.rule_id == "ZAP-CF-004"


def test_bandit_issue_in_test_file_is_false_positive(classifier):
    result = classifier.classify(_bandit("B101", "LOW", "HIGH", "tests/test_auth.py"))
    assert result.classification == "false_positive"
    assert result.rule_id == "BAN-FP-001"


def test_bandit_high_confidence_in_production_code_is_confirmed(classifier):
    result = classifier.classify(_bandit("B608", "HIGH", "HIGH", "backend/src/routes/search.py"))
    assert result.classification == "confirmed"
    assert result.rule_id == "BAN-CF-001"


def test_bandit_high_severity_with_nosec_is_not_suppressed(classifier):
    result = classifier.classify(_bandit("B311", "HIGH", "HIGH", "src/x.py", nosec=True))
    assert result.classification != "false_positive"


def test_trivy_fixable_critical_runtime_package_is_confirmed(classifier):
    result = classifier.classify(_trivy("CVE-2024-1", "cryptography", "CRITICAL", "runtime"))
    assert result.classification == "confirmed"
    assert result.rule_id == "TRV-CF-001"


def test_trivy_without_fix_needs_review(classifier):
    result = classifier.classify(_trivy("CVE-2024-2", "libxml2", "HIGH", "runtime", fixed=None))
    assert result.classification == "unverified"


def test_fix_verified_by_rescan_is_resolved(classifier):
    finding = _zap("40012", "High", 200, "text/html", f"<p>{XSS_TOKEN}</p>")
    finding.update(rescan_performed=True, rescan_detected=False)
    result = classifier.classify(finding)
    assert result.classification == "resolved"
    assert result.rule_id == "RES-001"


def test_finding_still_detected_after_rescan_is_not_resolved(classifier):
    finding = _zap("40012", "High", 200, "text/html", f"<p>{XSS_TOKEN}</p>")
    finding.update(rescan_performed=True, rescan_detected=True)
    assert classifier.classify(finding).classification == "confirmed"


# ---------------------------------------------------------------------------
# 3) Safety guard: 0% false suppression of High / Critical
# ---------------------------------------------------------------------------
GUARD_VARIANTS = {
    "not_found": (404, "text/html", "Not Found"),
    "not_reflected": (200, "text/html", "<p>No results</p>"),
    "html_encoded": (200, "text/html", f"<p>{XSS_ENCODED}</p>"),
    "inert_json": (200, "application/json", json.dumps({"q": XSS_TOKEN})),
}


@pytest.mark.parametrize("severity", ["High", "Critical", "HIGH", "critical"])
@pytest.mark.parametrize("variant", sorted(GUARD_VARIANTS))
def test_high_and_critical_findings_are_never_suppressed(classifier, severity, variant):
    status, content_type, body = GUARD_VARIANTS[variant]
    result = classifier.classify(_zap("40012", severity, status, content_type, body))
    assert result.classification == "unverified"
    assert result.safety_guard_applied is True
    assert result.rule_id == "SAFETY-001"
    assert "Suppressed rule" in result.explanation


@pytest.mark.parametrize("severity", [None, "Unknown", "", "weird"])
def test_unknown_severity_is_treated_as_protected(classifier, severity):
    result = classifier.classify(_zap("40012", severity, 404, "text/html", "Not Found"))
    assert result.classification == "unverified"
    assert result.safety_guard_applied is True


@pytest.mark.parametrize("severity", ["HIGH", "CRITICAL"])
def test_trivy_not_affected_statement_cannot_hide_high_or_critical(classifier, severity):
    finding = _trivy("CVE-2024-9", "openssl", severity, "runtime", vex_status="not_affected")
    result = classifier.classify(finding)
    assert result.classification == "unverified"
    assert result.rule_id == "TRV-UV-001"


def test_missing_evidence_never_suppresses_a_finding(classifier):
    finding = {"tool": "zap", "scanner_rule_id": "40012", "severity": "Medium", "url": "http://x"}
    assert classifier.classify(finding).classification == "unverified"


# ---------------------------------------------------------------------------
# 4) Evidence payload
# ---------------------------------------------------------------------------
def test_evidence_payload_has_rule_id_and_explanation(classifier):
    result = classifier.classify(_zap("40012", "Medium", 404, "text/html", "Not Found"))
    payload = json.loads(json.dumps(result.evidence))
    assert result.rule_id == "ZAP-FP-001"
    assert payload["decision"]["rule_id"] == result.rule_id
    assert payload["decision"]["explanation"] == result.explanation
    assert payload["decision"]["classifier_version"] == classifier.version
    assert payload["scanner"]["tool"] == "zap"
    assert payload["matched_conditions"]
    assert result.evidence_sha256 == ec._hash_evidence(result.evidence)


def test_classification_is_deterministic(classifier):
    finding = _zap("40012", "Medium", 200, "application/json", json.dumps({"q": XSS_TOKEN}))
    first, second = classifier.classify(finding), classifier.classify(finding)
    assert (first.classification, first.rule_id, first.explanation) == (
        second.classification, second.rule_id, second.explanation)


# ---------------------------------------------------------------------------
# 5) Robustness and speed
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad_input", [{}, {"tool": "zap", "http_status": "abc"}, {"severity": 5}, "not a dict", None])
def test_bad_input_never_crashes_and_is_kept_for_review(classifier, bad_input):
    result = classifier.classify(bad_input)
    assert result.classification == "unverified"
    assert result.rule_id
    assert result.explanation


def test_large_response_body_stays_fast(classifier):
    result = classifier.classify(_zap("40012", "Medium", 200, "text/html", "x" * 200_000))
    assert result.classification_ms < 100
    assert len(json.dumps(result.evidence)) < 20_000


def test_every_benchmark_finding_classifies_in_under_100ms(classifier):
    for result in classifier.classify_many(item["finding"] for item in BENCHMARK):
        assert result.classification_ms < 100


# ---------------------------------------------------------------------------
# 6) Benchmark of 100 historical findings
# ---------------------------------------------------------------------------
def test_benchmark_contains_100_findings_with_all_classes():
    assert len(BENCHMARK) == 100
    assert len({item["id"] for item in BENCHMARK}) == 100
    assert {item["expected"] for item in BENCHMARK} == {"confirmed", "unverified", "false_positive", "resolved"}
    assert {item["finding"]["tool"] for item in BENCHMARK} == {"zap", "bandit", "trivy"}


def test_benchmark_accuracy_and_zero_false_suppression(classifier):
    report = ec.ClassificationEvaluator(classifier).evaluate(BENCHMARK)
    assert report["total"] == 100
    assert report["high_critical_suppressed"] == []
    assert report["wrongly_suppressed"] == []
    assert report["over_latency_budget"] == 0
    assert report["accuracy"] == 1.0, report["mismatches"]
    assert report["passed"] is True


def test_every_benchmark_decision_has_rule_id_and_explanation(classifier):
    for result in classifier.classify_many(item["finding"] for item in BENCHMARK):
        assert result.rule_id
        assert result.explanation.strip()
        assert result.evidence["decision"]["rule_id"] == result.rule_id


# ---------------------------------------------------------------------------
# 7) Evaluator itself
# ---------------------------------------------------------------------------
def test_evaluator_fails_when_accuracy_is_low(classifier):
    wrong = [{"id": "X1", "expected": "confirmed",
              "finding": _zap("40012", "Medium", 404, "text/html", "Not Found")}]
    report = ec.ClassificationEvaluator(classifier).evaluate(wrong)
    assert report["accuracy"] == 0.0
    assert report["passed"] is False
    assert report["mismatches"][0]["predicted"] == "false_positive"


def test_evaluator_detects_suppression_of_a_critical_finding():
    class Suppressor:
        config = {"classifications": ["confirmed", "unverified", "false_positive", "resolved"]}

        def classify(self, finding):
            return SimpleNamespace(classification="false_positive", classification_ms=0.1,
                                   severity="critical", rule_id="STUB")

    benchmark = [{"id": "C1", "expected": "confirmed", "finding": {}}]
    report = ec.ClassificationEvaluator(Suppressor()).evaluate(benchmark)
    assert report["high_critical_suppressed"] == ["C1"]
    assert report["passed"] is False


# ---------------------------------------------------------------------------
# 8) Database storage (in-memory SQLite, separate from the project database)
# ---------------------------------------------------------------------------
def _load_model():
    if "backend.src.database" not in sys.modules:
        os.environ["DATABASE_URL"] = "sqlite:///:memory:"
    try:
        from backend.src.models.vulnerability_finding import VulnerabilityFinding
    except Exception as exc:  # pragma: no cover - environment problem
        pytest.skip(f"backend models could not be imported: {exc!r}")
    return VulnerabilityFinding


def test_classified_findings_are_saved_in_the_database(classifier):
    VulnerabilityFinding = _load_model()
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    engine = create_engine("sqlite:///:memory:")
    VulnerabilityFinding.__table__.create(bind=engine)
    results = classifier.classify_many(item["finding"] for item in BENCHMARK)

    with Session(engine) as session:
        saved = ec.save_results(session, results)
        rows = session.query(VulnerabilityFinding).all()
        assert saved == 100 == len(rows)
        for row in rows:
            assert row.rule_id and row.explanation
            assert row.status == "open"
            assert row.evidence["decision"]["rule_id"] == row.rule_id
            assert VulnerabilityFinding.hash_evidence(row.evidence) == row.evidence_sha256
        assert not any(
            row.classification == "false_positive" and row.severity in ("high", "critical") for row in rows
        )