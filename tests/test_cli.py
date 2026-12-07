"""CLI tests, run through a real subprocess so the exit codes are real."""

from __future__ import annotations

import gzip
import os
import re
import subprocess
import sys
from pathlib import Path

from synthetic import MINIMAL_XML, new_doc, save_tree, write_minimal

from liveset import LiveSet
from liveset import alslib as A

ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "liveset.cli", *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_validate_clean_file(tmp_path):
    path = tmp_path / "clean.als"
    LiveSet.new().save(str(path))

    result = run_cli("validate", str(path))

    assert result.returncode == 0
    assert result.stdout == ""
    assert "valid" in result.stderr


def test_validate_prints_code_path_message(tmp_path):
    doc = new_doc()
    mixer = doc.root.find("MainTrack/DeviceChain/Mixer")
    from xml.etree import ElementTree as ET

    ET.SubElement(mixer, "AutomationTarget", {"Id": "0"})
    path = tmp_path / "broken.als"
    save_tree(doc.tree, path)

    result = run_cli("validate", str(path))

    assert result.returncode == 1
    lines = result.stdout.splitlines()
    assert lines
    assert re.match(r"^target_id_zero \S+ <AutomationTarget> has Id 0$", lines[0])
    assert all(re.match(r"^[a-z_0-9]+ \S+ .+$", line) for line in lines)


def test_validate_missing_file(tmp_path):
    result = run_cli("validate", str(tmp_path / "nope.als"))

    assert result.returncode == 2
    assert "cannot read" in result.stderr


def test_roundtrip_canonical_file(tmp_path):
    path = tmp_path / "set.als"
    LiveSet.new().save(str(path))

    result = run_cli("roundtrip", str(path))

    assert result.returncode == 0
    assert "xml:         identical" in result.stdout
    assert "deterministic" in result.stdout
    assert "bytes:       identical" in result.stdout


def test_roundtrip_rejects_byte_difference(tmp_path):
    path = tmp_path / "plain.als"
    path.write_text(MINIMAL_XML, encoding="utf-8")

    loose = run_cli("roundtrip", str(path))
    strict = run_cli("roundtrip", str(path), "--check")

    assert loose.returncode == 1
    assert "xml:         identical" in loose.stdout
    assert "differ (canonical container)" in loose.stdout
    assert strict.returncode == 1
    assert "validation:  clean" in strict.stdout


def test_roundtrip_check_accepts_canonical_file(tmp_path):
    path = tmp_path / "set.als"
    LiveSet.new().save(str(path))

    result = run_cli("roundtrip", str(path), "--check")

    assert result.returncode == 0
    assert "validation:  clean" in result.stdout


def test_roundtrip_reports_canonicalisation(tmp_path):
    """A stale NextPointeeId is rewritten, so the canonical XML changes."""
    path = tmp_path / "stale.als"
    doc = new_doc()
    doc.root.find("NextPointeeId").set("Value", str(A.max_global_id(doc.tree)))
    save_tree(doc.tree, path)

    result = run_cli("roundtrip", str(path))

    assert result.returncode == 1
    assert "xml:         changed" in result.stdout


def test_gzip_readable_by_cli(tmp_path):
    path = tmp_path / "set.als"
    write_minimal(path)
    assert gzip.decompress(path.read_bytes()).startswith(A.XMLDECL.encode())

    result = run_cli("validate", str(path))

    assert result.returncode == 0


def test_help_lists_commands():
    result = run_cli("--help")

    assert result.returncode == 0
    assert "validate" in result.stdout
    assert "roundtrip" in result.stdout
