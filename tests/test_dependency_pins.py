"""Invariants for the dependency lock (audit finding benchmarks#2).

The runtime parses third-party HTML, XLSX and Parquet, so the parser
dependencies must be floor-pinned, hash-locked and reproducible.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "requirements.txt"
REQUIREMENTS_IN = ROOT / "requirements.in"
PYPROJECT = ROOT / "pyproject.toml"

# Packages that turn untrusted bytes into objects, plus the network client.
SECURITY_SENSITIVE = {
    "beautifulsoup4": (4, 13, 4),
    "openpyxl": (3, 1, 5),
    "pandas": (2, 2, 3),
    "pyarrow": (17, 0, 0),
    "requests": (2, 32, 4),
}


def _pinned_versions(text: str) -> dict[str, str]:
    return dict(re.findall(r"^([A-Za-z0-9._-]+)==([^\s\\]+)", text, re.MULTILINE))


def test_every_requirement_is_exactly_pinned_and_hashed():
    text = REQUIREMENTS.read_text(encoding="utf-8")
    unpinned = [
        line
        for line in text.splitlines()
        if line and not line.startswith(("#", " ", "-")) and "==" not in line
    ]
    assert unpinned == [], f"unpinned requirement lines: {unpinned}"
    for line in text.splitlines():
        if re.match(r"^[A-Za-z0-9._-]+==", line):
            assert line.rstrip().endswith("\\"), f"requirement has no hash block: {line}"
    assert text.count("--hash=sha256:") > 100


def test_security_sensitive_parsers_are_floored_at_a_known_version():
    text = REQUIREMENTS_IN.read_text(encoding="utf-8")
    for name, floor in SECURITY_SENSITIVE.items():
        match = re.search(rf"^{name}>=\s*([\d.]+)", text, re.MULTILINE)
        assert match, f"{name} has no explicit minimum in requirements.in"
        assert tuple(int(part) for part in match.group(1).split(".")) >= floor


def test_locked_versions_satisfy_the_declared_floors():
    locked = _pinned_versions(REQUIREMENTS.read_text(encoding="utf-8"))
    for name, floor in SECURITY_SENSITIVE.items():
        assert name in locked, f"{name} is missing from the lock"
        assert tuple(int(part) for part in locked[name].split(".")) >= floor


def test_pyproject_declares_the_same_floors():
    text = PYPROJECT.read_text(encoding="utf-8")
    for name, floor in SECURITY_SENSITIVE.items():
        match = re.search(rf'"{name}>=([\d.]+)', text)
        assert match, f"{name} is not floor-pinned in pyproject.toml"
        assert tuple(int(part) for part in match.group(1).split(".")) >= floor


def test_lock_documents_the_regeneration_command():
    head = REQUIREMENTS.read_text(encoding="utf-8")[:400]
    assert "uv pip compile" in head
    assert "--generate-hashes" in head
