"""Container, writer and low-level helper tests."""

from __future__ import annotations

import gzip

import pytest
from synthetic import MINIMAL_XML, minimal_tree, write_minimal

from liveset import LiveSet
from liveset import alslib as A


def test_load_plain_xml(tmp_path):
    path = tmp_path / "plain.als"
    path.write_text(MINIMAL_XML, encoding="utf-8")

    doc = LiveSet.load(str(path))

    assert doc.minor_version() == "12.0_12300"
    assert [t.name for t in doc.tracks()] == ["MIDI"]
    assert not doc.validate()


def test_load_and_save_gzip_roundtrip(tmp_path):
    source = write_minimal(tmp_path / "source.als")
    output = tmp_path / "saved.als"

    doc = LiveSet.load(str(source))
    doc.save(str(output), validate=False, allow_newer_schema=True)

    assert A.load(str(source)).strip().endswith("</Ableton>")
    assert A.load(str(output)).strip().endswith("</Ableton>")
    assert minimal_tree().tag == "Ableton"
    assert not doc.validate()


def test_canonical_writer_is_deterministic(tmp_path):
    doc = LiveSet.new()
    first = tmp_path / "one.als"
    second = tmp_path / "two.als"

    doc.save(str(first))
    doc.save(str(second))

    assert first.read_bytes() == second.read_bytes()


def test_writer_gzip_invariants(tmp_path):
    path = tmp_path / "set.als"
    LiveSet.new().save(str(path))
    blob = path.read_bytes()

    assert blob[:4] == b"\x1f\x8b\x08\x00"
    assert blob[4:8] == b"\x00\x00\x00\x00", "gzip mtime must be zero"
    assert blob[8] == 0, "XFL byte must match Live"
    assert blob[9] == 3, "OS byte must be Unix"
    text = gzip.decompress(blob).decode("utf-8")
    assert text.startswith(A.XMLDECL)
    assert text.endswith("</Ableton>\n")


def test_dumps_uses_live_header():
    blob = A.dumps("<Ableton />")

    assert blob[0:4] == b"\x1f\x8b\x08\x00"
    assert blob[4:9] == b"\x00\x00\x00\x00\x00"
    assert blob[9] == 3
    assert gzip.decompress(blob) == b"<Ableton />"


def test_two_dumps_are_identical():
    xml = A.XMLDECL + "<Ableton />"

    assert A.dumps(xml) == A.dumps(xml)


def test_grid_snapping():
    assert A.GRID == 3_843_840
    assert A.snap_time(1) == 1
    assert A.snap_time(1 / 3) * A.GRID == pytest.approx(round((1 / 3) * A.GRID))
    assert A.snap_time(-0.5 / A.GRID) == -1 / A.GRID
    assert A.snap_time(0.5 / A.GRID) == 1 / A.GRID
    off_grid = 1 + 1e-9
    assert A.snap_time(off_grid) == 1


def test_global_id_detection():
    assert A.is_global_id_tag("AutomationTarget")
    assert A.is_global_id_tag("ControllerTargets.12")
    assert not A.is_global_id_tag("MidiTrack")
    assert not A.is_global_id_tag("MidiClip")


def test_next_free_list_id():
    import xml.etree.ElementTree as ET

    holder = ET.fromstring(
        '<ClipSlotList><ClipSlot Id="0" /><ClipSlot Id="2" /><ClipSlot /></ClipSlotList>'
    )

    assert A.next_free_list_id(holder) == 3


def test_master_track_dialect():
    root = minimal_tree()
    assert A.master_track(root).tag == "MainTrack"
    assert A.master_track_tag(root) == "MainTrack"

    master = root.find("LiveSet/MainTrack")
    master.tag = "MasterTrack"
    root.set("MinorVersion", "11.0_436")

    assert A.master_track(root).tag == "MasterTrack"
    assert A.master_mixer(root) is not None
    assert A.master_devices(root) is not None


def test_live_set_accessors():
    root = minimal_tree()

    assert A.live_set(root).tag == "LiveSet"
    assert [t.tag for t in A.tracks(root)] == ["MidiTrack"]
    assert A.devices(A.tracks(root)[0]).tag == "Devices"
    assert len(A.session_slots(A.tracks(root)[0])) == 1
    assert A.clip_in_slot(A.tracks(root)[0], 0) is None
    assert A.clip_in_slot(A.tracks(root)[0], 99) is None


def test_no_live_set_raises():
    import xml.etree.ElementTree as ET

    with pytest.raises(ValueError, match="no LiveSet"):
        A.live_set(ET.Element("Ableton"))
