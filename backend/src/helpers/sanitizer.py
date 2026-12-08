from _future_ import annotations
import bleach
import re

ALLOWED_TAGS: list[str] = []
ALLOWED_ATTRIBUTES: dict[str, list[str]] = {}

def sanitize_html_input(raw_input: str) -> str:
    if not isinstance(raw_input, str):
        return raw_input
    return bleach.clean(raw_input, tags=ALLOWED_TAGS, attributes=ALLOWED_ATTRIBUTES, strip=True)

def check_sql_injection_patterns(value: str) -> bool:
    if not isinstance(value, str):
        return False
    sql_patterns = [
        r"(?i)(\bUNION\b.*\bSELECT\b)",
        r"(?i)(\bSELECT\b.*\bFROM\b)",
        r"(?i)(\bDROP\b.*\bTABLE\b)",
        r"(?i)(\bINSERT\b.*\bINTO\b)",
        r"(?i)(\bDELETE\b.*\bFROM\b)",
        r"(--|#|/\|\/)",
        r"(\bOR\b\s+['\"]?\d+['\"]?\s*=\s*['\"]?\d+)"
    ]
    for pattern in sql_patterns:
        if re.search(pattern, value):
            return True
    return False
