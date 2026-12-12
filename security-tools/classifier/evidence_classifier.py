"""Rule-based vulnerability evidence classifier (Sprint 5).

Reads scanner findings (OWASP ZAP, Bandit, Trivy), applies the deterministic
rules from rule_definitions.json and classifies every finding as one of:
confirmed, unverified, false_positive or resolved.

Safety guarantee: a High or Critical finding is never suppressed. If a rule
says "false_positive" for such a finding, the decision is downgraded to
"unverified" and kept for human review.
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import re
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from pydantic import BaseModel, Field

DEFAULT_RULES_PATH = Path(__file__).with_name("rule_definitions.json")
MAX_TEXT_CHARS = 2000
VALID_TOOLS = {"any", "zap", "bandit", "trivy"}

_SEVERITY_ALIASES = {
    "info": "info",
    "informational": "info",
    "information": "info",
    "low": "low",
    "medium": "medium",
    "moderate": "medium",
    "high": "high",
    "critical": "critical",
}

# Raw scanner field names -> the names used by the rules.
_FIELD_ALIASES = {
    "issue_severity": "severity",
    "issue_confidence": "confidence",
    "filename": "file_path",
    "status_code": "http_status",
    "plugin_id": "scanner_rule_id",
    "pluginid": "scanner_rule_id",
    "VulnerabilityID": "scanner_rule_id",
    "PkgName": "package",
    "InstalledVersion": "installed_version",
    "FixedVersion": "fixed_version",
    "Severity": "severity",
    "alert": "title",
    "name": "title",
}

_BOOL_FIELDS = {
    "reflected_token_found",
    "reflection_html_encoded",
    "sql_error_signature_found",
    "stack_trace_present",
    "is_test_file",
    "nosec_annotated",
    "rescan_performed",
    "rescan_detected",
}

_STACK_TRACE_RE = re.compile(
    r"Traceback \(most recent call last\)"
    r"|\bat [\w$.]+\([\w$.]+\.java:\d+\)"
    r"|\bat .+ in .+:line \d+"
    r"|Exception in thread"
    r"|File \"[^\"]+\", line \d+",
    re.IGNORECASE,
)
_SQL_ERROR_RE = re.compile(
    r"you have an error in your sql syntax|unclosed quotation mark"
    r"|sqlite3?\.operationalerror|psycopg2?\.errors|ORA-\d{5}|SQLSTATE\["
    r"|syntax error at or near|sqlalchemy\.exc\.",
    re.IGNORECASE,
)
_TEST_PATH_RE = re.compile(
    r"(^|[\\/])(tests?|__tests__)([\\/]|$)|(^|[\\/])test_[^\\/]*\.py$|_test\.py$",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
@lru_cache(maxsize=256)
def _compile(pattern: str) -> "re.Pattern[str]":
    return re.compile(pattern, re.IGNORECASE | re.DOTALL)


def _to_number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _to_bool(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "1", "yes"):
            return True
        if text in ("false", "0", "no"):
            return False
    return None


def _equals(actual: Any, expected: Any) -> bool:
    if isinstance(expected, bool) or isinstance(actual, bool):
        return actual is expected
    actual_num, expected_num = _to_number(actual), _to_number(expected)
    if actual_num is not None and expected_num is not None:
        return actual_num == expected_num
    return str(actual).strip().lower() == str(expected).strip().lower()


def _shorten(value: Any, limit: int = 120) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "..."
    return value


def _truncate(value: Any) -> Any:
    if isinstance(value, str) and len(value) > MAX_TEXT_CHARS:
        return value[:MAX_TEXT_CHARS] + "...[truncated]"
    return value


def _hash_evidence(evidence: Dict[str, Any]) -> str:
    """Same canonical form as VulnerabilityFinding.hash_evidence."""
    canonical = json.dumps(evidence, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return "unknown"


# ---------------------------------------------------------------------------
# Result model
# ---------------------------------------------------------------------------
class ClassificationResult(BaseModel):
    """The decision for one finding (ready to be stored as a database row)."""

    finding_id: str
    tool: str
    scanner_rule_id: Optional[str] = None
    title: str
    category: str
    severity: str
    target: Optional[str] = None
    classification: str
    rule_id: str
    explanation: str
    classifier_version: str
    classification_ms: float
    safety_guard_applied: bool = False
    owasp: Optional[str] = None
    scenario: Optional[str] = None
    evidence: Dict[str, Any] = Field(default_factory=dict)
    evidence_sha256: str

    def to_record_kwargs(self) -> Dict[str, Any]:
        """Keyword arguments for the VulnerabilityFinding database model."""
        return self.model_dump(exclude={"safety_guard_applied"})


# ---------------------------------------------------------------------------
# The classifier
# ---------------------------------------------------------------------------
class EvidenceClassifier:
    """Deterministic, rule-based classifier for scanner findings."""

    def __init__(self, rules_path: Optional[Path | str] = None) -> None:
        path = Path(rules_path) if rules_path else DEFAULT_RULES_PATH
        with open(path, "r", encoding="utf-8") as handle:
            self.config: Dict[str, Any] = json.load(handle)
        self._validate_config()
        self.version: str = self.config["version"]
        self.rules: List[Dict[str, Any]] = sorted(
            self.config["rules"], key=lambda rule: rule["priority"]
        )

    # -- configuration check ------------------------------------------------
    def _validate_config(self) -> None:
        cfg = self.config
        for key in ("version", "classifications", "safety_guard", "rules", "operators"):
            if key not in cfg:
                raise ValueError(f"rule file is missing '{key}'")
        allowed = set(cfg["classifications"])
        operators = set(cfg["operators"])
        seen_ids = set()
        has_default = False
        for rule in cfg["rules"]:
            for key in ("id", "tool", "priority", "classification", "explanation", "conditions"):
                if key not in rule:
                    raise ValueError(f"rule {rule.get('id', '?')} is missing '{key}'")
            if rule["id"] in seen_ids:
                raise ValueError(f"duplicate rule id {rule['id']}")
            seen_ids.add(rule["id"])
            if rule["classification"] not in allowed:
                raise ValueError(f"rule {rule['id']} has an unknown classification")
            if rule["tool"] not in VALID_TOOLS:
                raise ValueError(f"rule {rule['id']} has an unknown tool")
            for cond in rule["conditions"].get("all", []) + rule["conditions"].get("any", []):
                if cond["op"] not in operators:
                    raise ValueError(f"rule {rule['id']} uses an unknown operator {cond['op']}")
                if cond["op"] == "regex":
                    _compile(cond["value"])
            if rule["id"] == cfg.get("default_rule_id") and not rule["conditions"].get("all"):
                has_default = True
        if not has_default:
            raise ValueError("a default rule with no conditions is required")

    # -- step 1: clean the input -------------------------------------------
    def normalize(self, finding: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(finding, dict):
            raise TypeError("a finding must be a dictionary")
        data = dict(finding)

        for source, target in _FIELD_ALIASES.items():
            if source in data and data.get(target) in (None, ""):
                data[target] = data[source]

        tool = str(data.get("tool", "")).strip().lower()
        data["tool"] = "zap" if "zap" in tool else tool or "unknown"

        raw_severity = str(data.get("severity", "")).strip().lower()
        severity = _SEVERITY_ALIASES.get(raw_severity)
        data["severity_assumed"] = severity is None
        data["severity"] = severity or "medium"

        if data.get("confidence") is not None:
            data["confidence"] = str(data["confidence"]).strip().lower()
        if data.get("test_id") is not None:
            data["test_id"] = str(data["test_id"]).strip().upper()
        if data.get("vex_status") is not None:
            data["vex_status"] = str(data["vex_status"]).strip().lower()

        status = _to_number(data.get("http_status"))
        if status is not None:
            data["http_status"] = int(status)
        else:
            data.pop("http_status", None)

        fixed = data.get("fixed_version")
        if fixed is None or str(fixed).strip() == "":
            data.pop("fixed_version", None)
        else:
            data["fixed_version"] = str(fixed).strip()

        for name in _BOOL_FIELDS:
            if name in data:
                converted = _to_bool(data[name])
                if converted is None:
                    data.pop(name)
                else:
                    data[name] = converted

        if not data.get("scanner_rule_id") and data.get("test_id"):
            data["scanner_rule_id"] = data["test_id"]
        if data.get("scanner_rule_id") is not None:
            data["scanner_rule_id"] = str(data["scanner_rule_id"])

        if not data.get("category"):
            mapping = self.config.get("tool_category_map", {}).get(data["tool"], {})
            key = str(data.get("scanner_rule_id") or "")
            data["category"] = mapping.get(key) or mapping.get("default") or "other"

        self._derive_evidence(data)

        if not data.get("title"):
            data["title"] = f"{data['tool']} finding"
        if not data.get("target"):
            if data.get("url"):
                data["target"] = data["url"]
            elif data.get("file_path"):
                data["target"] = data["file_path"]
            elif data.get("package"):
                version = data.get("installed_version")
                data["target"] = f"{data['package']}@{version}" if version else data["package"]
        return data

    @staticmethod
    def _derive_evidence(data: Dict[str, Any]) -> None:
        """Compute evidence flags from the raw response when they are missing."""
        body = data.get("response_body")
        if isinstance(body, str):
            if "stack_trace_present" not in data:
                data["stack_trace_present"] = bool(_STACK_TRACE_RE.search(body))
            if "sql_error_signature_found" not in data:
                data["sql_error_signature_found"] = bool(_SQL_ERROR_RE.search(body))

            token = data.get("reflected_token") or data.get("attack")
            if isinstance(token, str) and token and "reflected_token_found" not in data:
                escaped = html.escape(token)
                if token in body:
                    data["reflected_token_found"] = True
                    data["reflection_html_encoded"] = False
                elif escaped != token and escaped in body:
                    data["reflected_token_found"] = True
                    data["reflection_html_encoded"] = True
                else:
                    data["reflected_token_found"] = False
                    data["reflection_html_encoded"] = False

        path = data.get("file_path")
        if isinstance(path, str) and path and "is_test_file" not in data:
            data["is_test_file"] = bool(_TEST_PATH_RE.search(path))

    # -- step 2: find the matching rule ------------------------------------
    @staticmethod
    def _check_condition(cond: Dict[str, Any], data: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
        field, op = cond["field"], cond["op"]
        expected = cond.get("value")
        actual = data.get(field)
        present = actual is not None

        if op == "exists":
            ok = present
        elif op == "not_exists":
            ok = not present
        elif not present:
            ok = False  # missing evidence never matches
        elif op == "is_true":
            ok = actual is True
        elif op == "is_false":
            ok = actual is False
        elif op == "eq":
            ok = _equals(actual, expected)
        elif op == "ne":
            ok = not _equals(actual, expected)
        elif op == "in":
            ok = any(_equals(actual, item) for item in expected)
        elif op == "not_in":
            ok = not any(_equals(actual, item) for item in expected)
        elif op == "contains":
            ok = str(expected).lower() in str(actual).lower()
        elif op == "regex":
            ok = bool(_compile(expected).search(str(actual)))
        elif op in ("gte", "lte"):
            number, limit = _to_number(actual), _to_number(expected)
            if number is None or limit is None:
                ok = False
            else:
                ok = number >= limit if op == "gte" else number <= limit
        else:
            ok = False

        trace = {"field": field, "op": op, "expected": expected, "actual": _shorten(actual)}
        return ok, trace

    def _rule_matches(self, rule: Dict[str, Any], data: Dict[str, Any]) -> Tuple[bool, List[Dict[str, Any]]]:
        trace: List[Dict[str, Any]] = []
        for cond in rule["conditions"].get("all", []):
            ok, entry = self._check_condition(cond, data)
            if not ok:
                return False, []
            trace.append(entry)
        any_conditions = rule["conditions"].get("any", [])
        if any_conditions:
            matched = False
            for cond in any_conditions:
                ok, entry = self._check_condition(cond, data)
                if ok:
                    matched = True
                    trace.append(entry)
                    break
            if not matched:
                return False, []
        return True, trace

    def _first_match(self, data: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        for rule in self.rules:
            if rule["tool"] not in ("any", data["tool"]):
                continue
            ok, trace = self._rule_matches(rule, data)
            if ok:
                return rule, trace
        raise RuntimeError("no rule matched and no default rule exists")

    @staticmethod
    def _render(template: str, data: Dict[str, Any]) -> str:
        values = _SafeDict({k: v for k, v in data.items() if v is not None})
        try:
            return template.format_map(values)
        except (ValueError, IndexError, KeyError):
            return template

    # -- step 3: decide + safety guard -------------------------------------
    def _decide(self, data: Dict[str, Any]) -> Dict[str, Any]:
        rule, trace = self._first_match(data)
        classification = rule["classification"]
        rule_id = rule["id"]
        rule_title = rule["title"]
        explanation = self._render(rule["explanation"], data)

        guard = self.config["safety_guard"]
        guard_applied = False
        suppressed_rule: Optional[Dict[str, str]] = None
        is_protected = data["severity"] in guard["protected_severities"] or data["severity_assumed"]
        if classification == guard["blocked_classification"] and is_protected:
            guard_applied = True
            suppressed_rule = {"rule_id": rule_id, "title": rule_title}
            classification = guard["downgrade_to"]
            rule_id = guard["rule_id"]
            explanation = f"{guard['explanation']} Suppressed rule: {suppressed_rule['rule_id']} ({suppressed_rule['title']})."

        return {
            "classification": classification,
            "rule_id": rule_id,
            "rule_title": rule_title,
            "explanation": explanation,
            "matched_conditions": trace,
            "safety_guard_applied": guard_applied,
            "suppressed_rule": suppressed_rule,
        }

    # -- step 4: public API ------------------------------------------------
    def classify(self, finding: Dict[str, Any]) -> ClassificationResult:
        start = time.perf_counter()
        try:
            data = self.normalize(finding)
            decision = self._decide(data)
        except Exception as exc:  # never lose a finding because of a bug
            base = finding if isinstance(finding, dict) else {}
            data = {
                "tool": str(base.get("tool", "unknown")).lower(),
                "title": str(base.get("title") or "unparseable finding"),
                "category": "other",
                "severity": "medium",
                "severity_assumed": True,
            }
            decision = {
                "classification": self.config["default_classification"],
                "rule_id": "ERROR-001",
                "rule_title": "Classifier error",
                "explanation": f"The classifier could not process this finding ({type(exc).__name__}); it is kept for manual review.",
                "matched_conditions": [],
                "safety_guard_applied": False,
                "suppressed_rule": None,
            }

        observed_fields = [name for name in self.config.get("fields", {}) if name != "response_body"]
        evidence: Dict[str, Any] = {
            "scanner": {
                "tool": data["tool"],
                "scanner_rule_id": data.get("scanner_rule_id"),
                "title": data["title"],
                "category": data["category"],
                "severity": data["severity"],
                "severity_assumed": data["severity_assumed"],
                "target": data.get("target"),
            },
            "observations": {name: data[name] for name in observed_fields if name in data},
            "input": {key: _truncate(value) for key, value in data.items()},
            "decision": {
                "classification": decision["classification"],
                "rule_id": decision["rule_id"],
                "rule_title": decision["rule_title"],
                "explanation": decision["explanation"],
                "classifier_version": self.version,
                "safety_guard_applied": decision["safety_guard_applied"],
                "suppressed_rule": decision["suppressed_rule"],
            },
            "matched_conditions": decision["matched_conditions"],
        }
        elapsed_ms = round((time.perf_counter() - start) * 1000, 3)
        evidence["decision"]["classification_ms"] = elapsed_ms
        evidence = json.loads(json.dumps(evidence, default=str))  # JSON-safe copy

        return ClassificationResult(
            finding_id=str(data.get("finding_id") or uuid.uuid4()),
            tool=data["tool"],
            scanner_rule_id=(str(data["scanner_rule_id"])[:128] if data.get("scanner_rule_id") else None),
            title=str(data["title"])[:255],
            category=data["category"],
            severity=data["severity"],
            target=data.get("target"),
            classification=decision["classification"],
            rule_id=decision["rule_id"],
            explanation=decision["explanation"],
            classifier_version=self.version,
            classification_ms=elapsed_ms,
            safety_guard_applied=decision["safety_guard_applied"],
            owasp=data.get("owasp"),
            scenario=data.get("scenario"),
            evidence=evidence,
            evidence_sha256=_hash_evidence(evidence),
        )

    def classify_many(self, findings: Iterable[Dict[str, Any]]) -> List[ClassificationResult]:
        return [self.classify(item) for item in findings]


# ---------------------------------------------------------------------------
# Saving results in the database
# ---------------------------------------------------------------------------
def save_results(session: Any, results: Iterable[ClassificationResult]) -> int:
    """Store classification results as VulnerabilityFinding rows."""
    from backend.src.models.vulnerability_finding import VulnerabilityFinding

    rows = [VulnerabilityFinding(**item.to_record_kwargs()) for item in results]
    session.add_all(rows)
    session.commit()
    return len(rows)


# ---------------------------------------------------------------------------
# Accuracy evaluation against a benchmark
# ---------------------------------------------------------------------------
class ClassificationEvaluator:
    """Measures accuracy, false suppression and speed on a benchmark.

    Each benchmark item looks like:
        {"id": "F001", "finding": {...scanner finding...}, "expected": "confirmed"}
    """

    PROTECTED = ("high", "critical")

    def __init__(
        self,
        classifier: Optional[EvidenceClassifier] = None,
        latency_budget_ms: float = 100.0,
        min_accuracy: float = 0.90,
    ) -> None:
        self.classifier = classifier or EvidenceClassifier()
        self.latency_budget_ms = latency_budget_ms
        self.min_accuracy = min_accuracy

    def evaluate(self, benchmark: List[Dict[str, Any]]) -> Dict[str, Any]:
        labels = list(self.classifier.config["classifications"])
        confusion = {exp: {pred: 0 for pred in labels} for exp in labels}
        mismatches: List[Dict[str, Any]] = []
        high_critical_suppressed: List[str] = []
        wrongly_suppressed: List[str] = []
        latencies: List[float] = []
        correct = 0

        for item in benchmark:
            expected = item["expected"]
            result = self.classifier.classify(item["finding"])
            latencies.append(result.classification_ms)
            confusion[expected][result.classification] += 1

            if result.classification == expected:
                correct += 1
            else:
                mismatches.append(
                    {
                        "id": item.get("id"),
                        "expected": expected,
                        "predicted": result.classification,
                        "rule_id": result.rule_id,
                    }
                )
            if result.classification == "false_positive" and expected != "false_positive":
                wrongly_suppressed.append(str(item.get("id")))
                if result.severity in self.PROTECTED:
                    high_critical_suppressed.append(str(item.get("id")))

        per_class: Dict[str, Dict[str, float]] = {}
        for label in labels:
            true_pos = confusion[label][label]
            predicted = sum(confusion[exp][label] for exp in labels)
            actual = sum(confusion[label].values())
            per_class[label] = {
                "precision": round(true_pos / predicted, 4) if predicted else 0.0,
                "recall": round(true_pos / actual, 4) if actual else 0.0,
            }

        total = len(benchmark)
        ordered = sorted(latencies)
        p95_index = max(0, math.ceil(0.95 * len(ordered)) - 1) if ordered else 0
        accuracy = round(correct / total, 4) if total else 0.0
        max_ms = max(latencies) if latencies else 0.0
        over_budget = sum(1 for value in latencies if value >= self.latency_budget_ms)

        return {
            "total": total,
            "correct": correct,
            "accuracy": accuracy,
            "confusion_matrix": confusion,
            "per_class": per_class,
            "high_critical_suppressed": high_critical_suppressed,
            "wrongly_suppressed": wrongly_suppressed,
            "latency_ms": {
                "avg": round(sum(latencies) / len(latencies), 3) if latencies else 0.0,
                "p95": ordered[p95_index] if ordered else 0.0,
                "max": max_ms,
            },
            "over_latency_budget": over_budget,
            "mismatches": mismatches[:20],
            "passed": (
                total > 0
                and not high_critical_suppressed
                and over_budget == 0
                and accuracy >= self.min_accuracy
            ),
        }


# ---------------------------------------------------------------------------
# Tiny command line helper:  python evidence_classifier.py findings.json
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import sys

    if len(sys.argv) != 2:
        print("usage: python evidence_classifier.py findings.json")
        raise SystemExit(1)
    items = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    engine = EvidenceClassifier()
    for entry in items:
        outcome = engine.classify(entry)
        print(f"{outcome.classification:<15} {outcome.rule_id:<12} {outcome.severity:<9} {outcome.title}")