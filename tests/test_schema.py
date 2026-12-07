"""Schema introspection: optional, environment-driven, never required."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from liveset import alslib as A

SCHEMA_XML = """<Schema>
  <MidiTrack>
    <Name Type="0" />
    <Color Type="0" />
    <Devices Type="-1" />
  </MidiTrack>
  <Devices>
    <Device Type="-1" />
  </Devices>
</Schema>
"""


def _schema_dir(tmp_path):
    (tmp_path / "12.0_12049.txt").write_text(SCHEMA_XML, encoding="utf-8")
    (tmp_path / "12.0_12300.txt").write_text(SCHEMA_XML, encoding="utf-8")
    (tmp_path / "not-a-schema.txt").write_text("ignored", encoding="utf-8")
    return tmp_path


def test_schema_version_key():
    assert A.schema_version_key("12.0_12300") == (12, 0, 12300)
    assert A.schema_version_key("11.0_436") == (11, 0, 436)
    assert A.schema_version_key(None) is None
    assert A.schema_version_key("12.0") is None
    assert A.schema_version_key("12.0_12300_beta") is None


def test_installed_schema_versions(tmp_path):
    directory = _schema_dir(tmp_path)

    versions = A.installed_schema_versions(str(directory))

    assert versions == ["12.0_12049", "12.0_12300"]
    assert A.newest_schema_version(str(directory)) == "12.0_12300"


def test_schema_openable(tmp_path):
    directory = _schema_dir(tmp_path)

    assert A.schema_openable("12.0_12049", str(directory))
    assert A.schema_openable("12.0_12300", str(directory))
    assert not A.schema_openable("12.0_12402", str(directory))
    assert not A.schema_openable("99.0_99999", str(directory))
    assert A.schema_openable("12.0_12300", str(tmp_path / "missing"))


def test_schema_tags(tmp_path):
    directory = _schema_dir(tmp_path)

    tags = A.schema_tags("12.0_12300", str(directory))

    assert tags == {"MidiTrack", "Name", "Color", "Devices", "Device"}
    assert A.schema_tags("99.0_99999", str(directory)) is None
    assert A.schema_tags(None, str(directory)) is None


def test_schema_members(tmp_path):
    directory = _schema_dir(tmp_path)

    members = A._schema_members("12.0_12300", str(directory))

    assert members is not None
    assert members["MidiTrack"] == {"Name": "0", "Color": "0", "Devices": "-1"}
    assert members["Devices"] == {"Device": "-1"}


def test_schema_helpers_are_optional(monkeypatch):
    monkeypatch.setattr(A, "SCHEMA_DIR", None)

    assert A.installed_schema_versions() == []
    assert A.newest_schema_version() is None
    assert A.schema_openable("99.0_99999")
    assert A.schema_tags("12.0_12300") is None
    assert A._schema_members("12.0_12300") is None


def test_strip_unsupported_members_uses_fallback(monkeypatch):
    monkeypatch.setattr(A, "SCHEMA_DIR", None)
    el = ET.fromstring(
        "<MidiTrack><Color /><MpePitchBendUsesTuning /><IsTuned /></MidiTrack>"
    )

    removed = A.strip_unsupported_members(el, "12.0_12049")

    assert removed == 1
    assert el.find("MpePitchBendUsesTuning") is None
    assert el.find("IsTuned") is not None


def test_strip_unsupported_members_is_a_no_op_for_current_schema():
    el = ET.fromstring("<MidiTrack><MpePitchBendUsesTuning /><IsTuned /></MidiTrack>")

    assert A.strip_unsupported_members(el, "12.0_12300") == 0
    assert el.find("MpePitchBendUsesTuning") is not None


def test_normalise_device_list_ids():
    el = ET.fromstring(
        '<Track><Devices><A Id="0" /><B Id="0" /><C /></Devices></Track>'
    )

    A.normalise_device_list_ids(el)

    assert [d.get("Id") for d in el.findall("Devices/*")] == ["0", "1", None]


def test_schema_dir_defaults_to_none():
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env.pop("ABLETON_SCHEMA_DIR", None)
    env["PYTHONPATH"] = str(root / "src") + os.pathsep + env.get("PYTHONPATH", "")

    result = subprocess.run(
        [sys.executable, "-c", "import liveset.alslib as A; print(A.SCHEMA_DIR)"],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )

    assert result.stdout.strip() == "None"


@pytest.mark.skipif(not A.SCHEMA_DIR, reason="ABLETON_SCHEMA_DIR is not set")
def test_generated_documents_use_only_schema_tags():
    from liveset import LiveSet, midi_note

    tags = A.schema_tags("12.0_12300")
    if not tags:
        pytest.skip("12.0_12300 schema is not installed")

    doc = LiveSet.new()
    track = doc.tracks()[0]
    clip = doc.add_clip(track, [midi_note(60, 0, 1), midi_note(64, 1, 1)], bars=2)
    doc.add_per_note_events(clip, 1, -2, [(0, 0), (0.5, 2048)])
    group = doc.add_group_track("GROUP")
    doc.add_midi_track("MEMBER", group=group)
    doc.add_audio_track("AUDIO")
    doc.add_return_track("RETURN")

    unknown = {el.tag for el in doc.tree.iter() if el.tag not in tags}
    assert unknown == {"Ableton"}
