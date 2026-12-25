"""Shared setup for the chaos tests."""
import sys
from pathlib import Path

CHAOS_DIR = Path(__file__).resolve().parents[2] / "security-tools" / "chaos"
if str(CHAOS_DIR) not in sys.path:  # "security-tools" has a hyphen, so it cannot be imported as a package
    sys.path.insert(0, str(CHAOS_DIR))


def pytest_configure(config):
    config.addinivalue_line("markers", "docker: needs Docker + CHAOS_DOCKER=1 (real tc/iptables lab)")