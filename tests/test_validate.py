"""Negative tests for every validator and audit code that can be built synthetically."""

from __future__ import annotations

import copy
import xml.etree.ElementTree as ET

import pytest
from synthetic import audit_codes, codes, first_problem, new_doc

from liveset import alslib as A
from liveset import midi_note

needs_schema = pytest.mark.skipif(
    not A.SCHEMA_DIR, reason="set ABLETON_SCHEMA_DIR to run schema-aware checks"
)


# --------------------------------------------------------------------------
# document level
# --------------------------------------------------------------------------

def test_valid_document_has_no_problems():
    doc = new_doc()
    assert doc.validate() == []
    assert doc.audit() == []


def test_no_liveset():
    root = ET.Element("Ableton")
    problems = A.validate(root)

    assert [p.code for p in problems] == ["no_liveset"]
    assert problems[0].path == "Ableton"
    assert str(problems[0]) == "no_liveset Ableton root has no LiveSet"
    assert [p.code for p in A.audit(root)] == ["no_liveset"]


def test_master_track_spelling_in_live_12():
    doc = new_doc()
    doc.root.find("MainTrack").tag = "MasterTrack"

    problems = A.validate(doc.tree)

    assert "master_track" in {p.code for p in problems}
    assert "master_track_missing" not in {p.code for p in problems}


def test_master_track_conflict():
    doc = new_doc()
    ET.SubElement(doc.root, "MasterTrack")

    found = codes(doc.tree)
    assert "master_track" in found
    assert "master_track_conflict" in found


def test_master_track_missing():
    doc = new_doc()
    doc.root.remove(doc.root.find("MainTrack"))

    assert "master_track_missing" in codes(doc.tree)


def test_master_track_accepted_in_live_11():
    doc = new_doc()
    doc.tree.set("MinorVersion", "11.0_436")
    doc.root.find("MainTrack").tag = "MasterTrack"

    assert "master_track" not in codes(doc.tree)


def test_next_pointee_missing_value():
    doc = new_doc()
    del doc.root.find("NextPointeeId").attrib["Value"]

    assert "next_pointee_missing" in codes(doc.tree)


def test_next_pointee_too_low():
    doc = new_doc()
    doc.root.find("NextPointeeId").set("Value", "1")

    assert "next_pointee_too_low" in codes(doc.tree)


# --------------------------------------------------------------------------
# global ids
# --------------------------------------------------------------------------

def _mixer(doc):
    return doc.root.find("MainTrack/DeviceChain/Mixer")


def test_target_id_missing():
    doc = new_doc()
    ET.SubElement(_mixer(doc), "AutomationTarget")

    assert "target_id_missing" in codes(doc.tree)


def test_target_id_not_int():
    doc = new_doc()
    ET.SubElement(_mixer(doc), "AutomationTarget", {"Id": "abc"})

    assert "target_id_not_int" in codes(doc.tree)


def test_target_id_zero():
    doc = new_doc()
    ET.SubElement(_mixer(doc), "AutomationTarget", {"Id": "0"})

    problem = first_problem(doc.tree, "target_id_zero")
    assert problem.path.startswith("Ableton/LiveSet/MainTrack")


def test_duplicate_target_id():
    doc = new_doc()
    existing = doc.root.find("MainTrack/DeviceChain/Mixer/Tempo/AutomationTarget")
    clone = copy.deepcopy(existing)
    _mixer(doc).append(clone)

    assert "duplicate_target_id" in codes(doc.tree)


def test_pointee_zero():
    doc = new_doc()
    envelope = A.make_automation_envelope(70, 0, [])
    doc.root.find("MainTrack/AutomationEnvelopes/Envelopes").append(envelope)

    assert "pointee_zero" in codes(doc.tree)


def test_orphan_pointee():
    doc = new_doc()
    envelope = A.make_automation_envelope(71, 999_999, [])
    doc.root.find("MainTrack/AutomationEnvelopes/Envelopes").append(envelope)

    assert "orphan_pointee" in codes(doc.tree)


# --------------------------------------------------------------------------
# track list
# --------------------------------------------------------------------------

def test_no_tracks():
    doc = new_doc()
    doc.root.remove(doc.root.find("Tracks"))

    assert "no_tracks" in codes(doc.tree)


def test_unknown_track_kind():
    doc = new_doc()
    ET.SubElement(doc.root.find("Tracks"), "BogusTrack", {"Id": "99"})

    assert "unknown_track_kind" in codes(doc.tree)


def test_track_id_missing():
    doc = new_doc()
    del doc.tracks()[0].element.attrib["Id"]

    assert "track_id_missing" in codes(doc.tree)


def test_duplicate_track_id():
    doc = new_doc()
    track = doc.tracks()[0].element
    container = doc.root.find("Tracks")
    container.append(copy.deepcopy(track))

    assert "duplicate_track_id" in codes(doc.tree)


def test_player_after_return():
    doc = new_doc()
    ret = doc.add_return_track("RETURN")
    container = doc.root.find("Tracks")
    container.remove(ret.element)
    container.insert(0, ret.element)

    assert "player_after_return" in codes(doc.tree)


def test_no_player_track():
    doc = new_doc()
    doc.add_return_track("RETURN")
    doc.remove_track("MIDI")

    assert "no_player_track" in codes(doc.tree)


def test_track_group_orphan():
    doc = new_doc()
    doc.tracks()[0].element.find("TrackGroupId").set("Value", "999")

    problem = first_problem(doc.tree, "track_group_orphan")
    assert "missing group 999" in problem.detail


def test_group_order():
    doc = new_doc()
    group = doc.add_group_track("GROUP")
    doc.add_midi_track("MEMBER", group=group)
    container = doc.root.find("Tracks")
    container.remove(group.element)
    container.append(group.element)

    assert "group_order" in codes(doc.tree)


def test_empty_group():
    doc = new_doc()
    group = doc.add_group_track("GROUP")

    problem = first_problem(doc.tree, "empty_group")
    assert problem.path.endswith("GroupTrack")
    assert group.element is not None


def test_freeze_slot_count():
    doc = new_doc()
    freeze = doc.tracks()[0].element.find("DeviceChain/FreezeSequencer/ClipSlotList")
    freeze.remove(list(freeze)[0])

    assert "freeze_slot_count" in codes(doc.tree)


def test_scene_slot_count():
    doc = new_doc()
    slots = doc.tracks()[0].element.find("DeviceChain/MainSequencer/ClipSlotList")
    slots.remove(list(slots)[0])

    found = codes(doc.tree)
    assert "scene_slot_count" in found
    assert "freeze_slot_count" in found


def test_too_many_sends():
    doc = new_doc()
    sends = doc.tracks()[0].element.find("DeviceChain/Mixer/Sends")
    holder = ET.SubElement(sends, "TrackSendHolder", {"Id": "0"})
    ET.SubElement(ET.SubElement(holder, "Send"), "Manual").set("Value", "0.5")

    assert "too_many_sends" in codes(doc.tree)


# --------------------------------------------------------------------------
# clips, notes and MPE
# --------------------------------------------------------------------------

def _clip(doc, notes=None, bars=1):
    return doc.add_clip(
        doc.tracks()[0],
        notes or [midi_note(60, 0, 1)],
        name="clip",
        bars=bars,
    )


def test_duplicate_note_id():
    doc = new_doc()
    clip = _clip(doc)
    notes = clip.find("Notes/KeyTracks/KeyTrack/Notes")
    notes.append(copy.deepcopy(list(notes)[0]))

    assert "duplicate_note_id" in codes(doc.tree)


def test_dangling_note_list():
    doc = new_doc()
    clip = _clip(doc)
    doc.add_per_note_events(clip, 999, 74, [(0, 64)])

    assert "dangling_note_list" in codes(doc.tree)


def test_bad_cc():
    doc = new_doc()
    clip = _clip(doc)
    store = clip.find("Notes/PerNoteEventStore/EventLists")
    lst = ET.SubElement(store, "PerNoteEventList", {"Id": "0", "NoteId": "1", "CC": "0"})
    ET.SubElement(lst, "Events")

    assert "bad_cc" in codes(doc.tree)


def test_duplicate_note_cc():
    doc = new_doc()
    clip = _clip(doc)
    doc.add_per_note_events(clip, 1, 74, [(0, 64)])
    doc.add_per_note_events(clip, 1, 74, [(0, 32)])

    assert "duplicate_note_cc" in codes(doc.tree)


def test_duplicate_key_track_id():
    doc = new_doc()
    clip = _clip(doc, [midi_note(60, 0, 1), midi_note(64, 0, 1)])
    tracks = clip.findall("Notes/KeyTracks/KeyTrack")
    assert len(tracks) == 2
    tracks[1].set("Id", tracks[0].get("Id"))

    assert "duplicate_key_track_id" in codes(doc.tree)


def test_key_track_child():
    doc = new_doc()
    clip = _clip(doc)
    ET.SubElement(clip.find("Notes/KeyTracks/KeyTrack/Notes"), "Bogus")

    assert "key_track_child" in codes(doc.tree)


def test_empty_clip_envelope():
    doc = new_doc()
    clip = _clip(doc)
    envelope = ET.Element("ClipEnvelope")
    ET.SubElement(ET.SubElement(envelope, "Automation"), "Events")
    clip.find("Envelopes/Envelopes").append(envelope)

    assert "empty_clip_envelope" in codes(doc.tree)


def test_first_event_time():
    doc = new_doc()
    target = doc.root.find("MainTrack/DeviceChain/Mixer/Tempo/AutomationTarget")
    envelope = A.make_automation_envelope(80, int(target.get("Id")), [(4, 1), (8, 2)])
    doc.root.find("MainTrack/AutomationEnvelopes/Envelopes").append(envelope)

    problem = first_problem(doc.tree, "first_event_time")
    assert "must be -63072000 or 0" in problem.detail


# --------------------------------------------------------------------------
# list ids and branches
# --------------------------------------------------------------------------

def test_duplicate_list_id():
    doc = new_doc()
    slots = doc.tracks()[0].element.find("DeviceChain/MainSequencer/ClipSlotList")
    clone = copy.deepcopy(list(slots)[0])
    slots.append(clone)

    assert "duplicate_list_id" in codes(doc.tree)


def test_branch_id_missing():
    doc = new_doc()
    branches = ET.SubElement(doc.root, "Branches")
    ET.SubElement(branches, "InstrumentBranch")

    assert "branch_id_missing" in codes(doc.tree)


# --------------------------------------------------------------------------
# audit: silent damage
# --------------------------------------------------------------------------

def test_group_routing_mismatch():
    doc = new_doc()
    routing = doc.tracks()[0].element.find("DeviceChain/AudioOutputRouting")
    routing.find("Target").set("Value", "AudioOut/GroupTrack")

    problem = first_problem(doc.tree, "group_routing_mismatch")
    assert "TrackGroupId says ungrouped" in problem.detail


def test_group_routing_mismatch_reverse():
    doc = new_doc()
    group = doc.add_group_track("GROUP")
    member = doc.add_midi_track("MEMBER", group=group)
    member.element.find("DeviceChain/AudioOutputRouting/Target").set(
        "Value", "AudioOut/Main")

    assert "group_routing_mismatch" in audit_codes(doc.tree)


def test_group_slot_count():
    doc = new_doc()
    group = doc.add_group_track("GROUP")
    slots = group.element.find("Slots")
    for slot in list(slots):
        slots.remove(slot)

    assert "group_slot_count" in audit_codes(doc.tree)


def test_group_freeze_slot_count():
    doc = new_doc()
    group = doc.add_group_track("GROUP")
    freeze = group.element.find("DeviceChain/FreezeSequencer/ClipSlotList")
    proto = copy.deepcopy(list(freeze)[0])
    freeze.append(copy.deepcopy(proto))
    freeze.append(copy.deepcopy(proto))

    assert "group_freeze_slot_count" in audit_codes(doc.tree)


def test_clip_time_mismatch():
    doc = new_doc()
    clip = doc.add_clip(doc.tracks()[0], [midi_note(60, 0, 1)], start_bar=2, bars=1)
    clip.find("CurrentStart").set("Value", "0")

    assert "clip_time_mismatch" in audit_codes(doc.tree)


def test_clip_end_before_start():
    doc = new_doc()
    clip = doc.add_clip(doc.tracks()[0], [midi_note(60, 0, 1)], start_bar=2, bars=1)
    clip.find("CurrentEnd").set("Value", "0")

    assert "clip_end_before_start" in audit_codes(doc.tree)


def test_arrangement_unsorted():
    doc = new_doc()
    track = doc.tracks()[0]
    doc.add_clip(track, [midi_note(60, 0, 1)], name="first", start_bar=2, bars=1)
    doc.add_clip(track, [midi_note(62, 0, 1)], name="second", start_bar=6, bars=1)
    events = track.element.find(
        "DeviceChain/MainSequencer/ClipTimeable/ArrangerAutomation/Events")
    events[:] = [events[1], events[0]]

    assert "arrangement_unsorted" in audit_codes(doc.tree)


def test_session_clip_time():
    doc = new_doc()
    slot = doc.tracks()[0].element.find(
        "DeviceChain/MainSequencer/ClipSlotList/ClipSlot")
    clip = A.make_midi_clip(0, [(0, 1, 60, 100)], 4)
    clip.set("Time", "4")
    slot.find("ClipSlot/Value").append(clip)

    assert "session_clip_time" in audit_codes(doc.tree)


def test_routing_orphan():
    doc = new_doc()
    routing = doc.tracks()[0].element.find("DeviceChain/AudioOutputRouting")
    routing.find("Target").set("Value", "AudioOut/Track.999999")

    assert "routing_orphan" in audit_codes(doc.tree)


def test_sends_pre_count():
    doc = new_doc()
    doc.add_return_track("RETURN")
    sends_pre = doc.root.find("SendsPre")
    ET.SubElement(sends_pre, "SendPreBool", {"Id": "99", "Value": "false"})

    assert "sends_pre_count" in audit_codes(doc.tree)


def test_note_value_clamp():
    doc = new_doc()
    clip = _clip(doc)
    note = clip.find(".//MidiNoteEvent")
    note.set("Velocity", "200")

    assert "note_value_clamp" in audit_codes(doc.tree)


def test_negative_duration():
    doc = new_doc()
    clip = _clip(doc)
    clip.find(".//MidiNoteEvent").set("Duration", "-1")

    assert "negative_duration" in audit_codes(doc.tree)


def test_note_off_grid():
    doc = new_doc()
    clip = _clip(doc)
    clip.find(".//MidiNoteEvent").set("Duration", "0.4200000001")

    assert "note_off_grid" in audit_codes(doc.tree)


def test_note_id_generator():
    doc = new_doc()
    clip = _clip(doc)
    clip.find("Notes/NoteIdGenerator/NextId").set("Value", "1")

    assert "note_id_generator" in audit_codes(doc.tree)


def test_midi_key_range():
    doc = new_doc()
    clip = _clip(doc)
    clip.find("Notes/KeyTracks/KeyTrack/MidiKey").set("Value", "200")

    assert "midi_key_range" in audit_codes(doc.tree)


def test_per_note_event_bounds():
    doc = new_doc()
    clip = _clip(doc)
    doc.add_per_note_events(clip, 1, 74, [(0, 64)])
    event = clip.find(".//PerNoteEvent")
    event.set("TimeOffset", "2")

    assert "per_note_event_bounds" in audit_codes(doc.tree)


def test_per_note_value_clamp():
    doc = new_doc()
    clip = _clip(doc)
    doc.add_per_note_events(clip, 1, -2, [(0, 0)])
    clip.find(".//PerNoteEvent").set("Value", "99999")

    assert "per_note_value_clamp" in audit_codes(doc.tree)


def test_duplicate_scene_id():
    doc = new_doc()
    scenes = doc.root.find("Scenes")
    scenes.append(copy.deepcopy(list(scenes)[0]))

    assert "duplicate_scene_id" in audit_codes(doc.tree)


# --------------------------------------------------------------------------
# schema-aware checks
# --------------------------------------------------------------------------

@needs_schema
def test_duplicate_compound_child_with_schema():
    doc = new_doc()
    track = doc.tracks()[0].element
    ET.SubElement(track, "Color").set("Value", "1")

    assert "duplicate_compound_child" in audit_codes(doc.tree)


@needs_schema
def test_schema_too_new_with_schema():
    doc = new_doc()
    doc.tree.set("MinorVersion", "99.0_99999")

    assert "schema_too_new" in audit_codes(doc.tree)


def test_duplicate_compound_child_without_schema_is_skipped(monkeypatch):
    monkeypatch.setattr(A, "SCHEMA_DIR", None)
    doc = new_doc()
    track = doc.tracks()[0].element
    ET.SubElement(track, "Color").set("Value", "1")

    assert "duplicate_compound_child" not in audit_codes(doc.tree)


def test_group_routing_helper():
    doc = new_doc()
    track = doc.tracks()[0].element

    A.set_group_routing(track, None)
    assert A.group_routing_mismatch(track) is None
    assert track.find("TrackGroupId").get("Value") == "-1"

    group = doc.add_group_track("GROUP")
    A.set_group_routing(track, int(group.element.get("Id")), doc.root)
    assert A.group_routing_mismatch(track) is None
    assert track.find("TrackGroupId").get("Value") == group.element.get("Id")

    with pytest.raises(ValueError, match="no GroupTrack"):
        A.set_group_routing(track, 123_456, doc.root)


def test_every_problem_has_a_path():
    doc = new_doc()
    doc.root.remove(doc.root.find("Tracks"))
    doc.root.remove(doc.root.find("MainTrack"))
    del doc.root.find("NextPointeeId").attrib["Value"]

    problems = doc.validate()

    assert problems
    for problem in problems:
        assert problem.path, problem
        assert len(str(problem).split(" ", 2)) == 3, str(problem)
