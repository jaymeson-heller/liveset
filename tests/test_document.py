"""Document model tests: tracks, clips, devices, automation, MPE, dialects."""

from __future__ import annotations

import struct
import wave
import xml.etree.ElementTree as ET

import pytest
from synthetic import minimal_tree, new_doc

from liveset import LiveSet, midi_note, midi_to_note, note_to_midi
from liveset import alslib as A

# --------------------------------------------------------------------------
# basics
# --------------------------------------------------------------------------

def test_new_is_valid_and_minimal():
    doc = LiveSet.new()

    assert doc.master_tag() == "MainTrack"
    assert [t.name for t in doc.tracks()] == ["MIDI"]
    assert [t.kind for t in doc.tracks()] == ["MidiTrack"]
    assert len(list(doc.root.find("Scenes"))) == 1
    assert doc.root.find("MainTrack/DeviceChain/Mixer/Tempo/Manual").get("Value") == "120"
    assert doc.validate() == []
    assert doc.audit() == []


def test_load_save_reload_is_structurally_identical(tmp_path):
    doc = new_doc()
    track = doc.tracks()[0]
    doc.add_clip(track, [midi_note(60, 0, 1), midi_note(67, 1, 1)], bars=2)
    first = tmp_path / "first.als"
    second = tmp_path / "second.als"

    doc.save(str(first))
    reloaded = LiveSet.load(str(first))
    reloaded.save(str(second))

    a = ET.tostring(ET.fromstring(A.load(str(first))))
    b = ET.tostring(ET.fromstring(A.load(str(second))))
    assert a == b
    assert first.read_bytes() == second.read_bytes()


def test_next_pointee_is_max_plus_one(tmp_path):
    doc = new_doc()
    doc.add_midi_track("SECOND")
    path = tmp_path / "set.als"
    doc.save(str(path))

    root = ET.fromstring(A.load(str(path)))
    declared = int(root.find("LiveSet/NextPointeeId").get("Value"))
    assert declared == A.max_global_id(root) + 1
    assert not A.validate(root)


def test_next_pointee_headroom_is_preserved(tmp_path):
    doc = new_doc()
    declared = int(doc.root.find("NextPointeeId").get("Value"))
    doc.root.find("NextPointeeId").set("Value", str(declared + 500))
    path = tmp_path / "set.als"

    doc.save(str(path))

    root = ET.fromstring(A.load(str(path)))
    assert int(root.find("LiveSet/NextPointeeId").get("Value")) == declared + 500


def test_note_name_helpers():
    assert note_to_midi("C3") == 60
    assert note_to_midi("G#1") == 44
    assert note_to_midi("F#2") == 54
    assert note_to_midi("Bb-1") == 22
    assert midi_to_note(60) == "C3"
    assert midi_to_note(44) == "G#1"
    assert midi_to_note(10) == "A#-2"
    with pytest.raises(ValueError, match="bad note name"):
        note_to_midi("H3")


# --------------------------------------------------------------------------
# song settings
# --------------------------------------------------------------------------

def test_tempo_and_scale():
    doc = new_doc()

    doc.set_tempo(132.5)
    assert doc.root.find("MainTrack/DeviceChain/Mixer/Tempo/Manual").get("Value") == "132.5"

    doc.set_scale("E", "minor")
    scale = doc.root.find("ScaleInformation")
    assert scale.find("Root").get("Value") == "4"
    assert scale.find("Name").get("Value") == "1"

    doc.set_scale("A", "major")
    assert scale.find("Root").get("Value") == "9"
    assert scale.find("Name").get("Value") == "0"


def test_set_tempo_scales_automation():
    doc = new_doc()
    tempo = doc.root.find("MainTrack/DeviceChain/Mixer/Tempo")
    target_id = tempo.find("AutomationTarget").get("Id")
    envelope = A.make_automation_envelope(
        50, int(target_id), [(-63072000, 120.0), (32, 60.0)]
    )
    doc.root.find("MainTrack/AutomationEnvelopes/Envelopes").append(envelope)

    doc.set_tempo(126)

    values = [float(e.get("Value")) for e in envelope.iter("FloatEvent")]
    assert values == [126.0, 63.0]
    assert tempo.find("Manual").get("Value") == "126"


def test_arrangement_loop():
    doc = new_doc()
    assert doc.arrangement_loop() == {"on": False, "start_bar": 3.0, "end_bar": 7.0}

    doc.arrange_loop(3, 11)
    loop = doc.arrangement_loop()
    assert loop["on"] is True
    assert loop["start_bar"] == 3
    assert loop["end_bar"] == 11
    transport = doc.root.find("Transport")
    assert transport.find("LoopStart").get("Value") == "8"
    assert transport.find("LoopLength").get("Value") == "32"

    with pytest.raises(ValueError, match="after"):
        doc.arrange_loop(8, 8)


def test_live_11_dialect(tmp_path):
    doc = new_doc()
    doc.tree.set("MinorVersion", "11.0_436")
    doc.root.find("MainTrack").tag = "MasterTrack"
    scale = doc.root.find("ScaleInformation")
    scale.find("Root").tag = "RootNote"
    scale.find("Name").set("Value", "Major")

    doc.set_tempo(140)
    doc.set_scale("E", "minor")

    assert doc.master_tag() == "MasterTrack"
    assert scale.find("RootNote").get("Value") == "4"
    assert scale.find("Name").get("Value") == "Minor"
    assert not doc.validate()
    path = tmp_path / "live11.als"
    doc.save(str(path), validate=True, allow_newer_schema=True)
    assert LiveSet.load(str(path)).master_tag() == "MasterTrack"


# --------------------------------------------------------------------------
# tracks, groups, sends
# --------------------------------------------------------------------------

def test_add_tracks_and_slots():
    doc = new_doc()
    doc.add_return_track("REVERB")
    doc.add_return_track("DELAY")
    track = doc.add_midi_track("BASS", color=14, volume_db=-6, sends=[0.25, 0.5])
    audio = doc.add_audio_track("DRUMS")
    group = doc.add_group_track("BUS")
    doc.add_midi_track("MEMBER", group=group)

    assert track.element.find("Color").get("Value") == "14"
    assert float(track.element.find("DeviceChain/Mixer/Volume/Manual").get("Value")) == pytest.approx(
        10 ** (-6 / 20), rel=1e-6
    )
    assert len(track.element.findall("DeviceChain/MainSequencer/ClipSlotList/ClipSlot")) == 1
    assert len(track.element.findall("DeviceChain/FreezeSequencer/ClipSlotList/ClipSlot")) == 1
    assert len(track.element.findall("DeviceChain/Mixer/Sends/TrackSendHolder")) == 2
    assert len(audio.element.findall("DeviceChain/Mixer/Sends/TrackSendHolder")) == 2
    assert len(group.element.findall("Slots/GroupTrackSlot")) == 1
    assert len(list(doc.root.find("SendsPre"))) == 2
    assert doc.validate() == []
    assert doc.audit() == []


def test_group_routing_is_written_twice():
    doc = new_doc()
    group = doc.add_group_track("GROUP")
    member = doc.add_midi_track("MEMBER", group=group)

    group_id = group.element.get("Id")
    assert member.element.find("TrackGroupId").get("Value") == group_id
    assert member.element.find(
        "DeviceChain/AudioOutputRouting/Target").get("Value") == "AudioOut/GroupTrack"
    assert member.element.find(
        "DeviceChain/AudioOutputRouting/UpperDisplayString").get("Value") == "Group"

    tags = [t.tag for t in doc.root.find("Tracks")]
    assert tags.index("GroupTrack") < tags.index("MidiTrack", tags.index("GroupTrack"))
    assert doc.validate() == []
    assert doc.audit() == []


def test_group_must_exist_to_route():
    doc = new_doc()
    member = doc.tracks()[0]
    member.element.find("TrackGroupId").set("Value", "999")

    codes = {p.code for p in doc.validate()}
    assert "track_group_orphan" in codes

    with pytest.raises(ValueError, match="no GroupTrack"):
        A.set_group_routing(member.element, 999, doc.root)


def test_remove_last_group_member_cleans_up():
    doc = new_doc()
    group = doc.add_group_track("GROUP")
    doc.add_midi_track("MEMBER", group=group)

    doc.remove_track("MEMBER")

    assert "empty_group" not in {p.code for p in doc.validate()}
    assert all(t.tag != "GroupTrack" for t in doc.root.find("Tracks"))
    assert doc.validate() == []


def test_clone_and_import_track(tmp_path):
    doc = new_doc()
    original = doc.tracks()[0]
    doc.add_clip(original, [midi_note(60, 0, 1)], bars=1)
    clone = doc.clone_track("MIDI", "COPY")

    assert clone.name == "COPY"
    assert clone.element is not original.element
    assert doc.validate() == []

    other = tmp_path / "other.als"
    doc.save(str(other))
    imported = doc.import_track(str(other), "COPY", "IMPORTED")
    assert imported.name == "IMPORTED"
    assert doc.validate() == []


def test_clone_group_is_refused():
    doc = new_doc()
    doc.add_group_track("GROUP")
    with pytest.raises(ValueError, match="empty group"):
        doc.clone_track("GROUP", "COPY")


def test_sends_follow_returns_even_when_added_late():
    doc = new_doc()
    doc.add_midi_track("LATE")
    doc.add_return_track("REVERB")

    for track in doc.root.find("Tracks"):
        assert len(track.findall("DeviceChain/Mixer/Sends/TrackSendHolder")) == 1
    assert len(list(doc.root.find("SendsPre"))) == 1
    assert doc.validate() == []
    assert doc.audit() == []


# --------------------------------------------------------------------------
# devices and parameters
# --------------------------------------------------------------------------

def test_device_element_and_params():
    doc = new_doc()
    device = ET.Element("TestDevice")
    gain = ET.SubElement(device, "Gain")
    ET.SubElement(gain, "Manual").set("Value", "0.5")
    count = ET.SubElement(device, "Count")
    ET.SubElement(count, "Manual").set("Value", "2")

    added = doc.add_device_element(doc.tracks()[0], device)

    assert added.get("Id") == "0"
    assert [d.tag for d in doc.devices("MIDI")] == ["TestDevice"]
    assert doc.get_param(added, "Gain") == "0.5"
    doc.set_param(added, "Gain", 1.5)
    assert doc.get_param(added, "Gain") == "1.5"
    doc.set_param(added, "Count", 3.0)
    assert doc.get_param(added, "Count") == "3", "integer literals stay integers"
    with pytest.raises(KeyError):
        doc.set_param(added, "Missing", 1)


# --------------------------------------------------------------------------
# clips, notes and automation
# --------------------------------------------------------------------------

def test_add_clip_placement_and_notes():
    doc = new_doc()
    track = doc.tracks()[0]
    clip = doc.add_clip(
        track,
        [midi_note(60, 0, 0.5), midi_note(63, 1 / 3, 0.5), midi_note(67, 2, 1)],
        name="c1",
        start_bar=2,
        bars=2,
        loop_bars=1,
    )

    assert clip.tag == "MidiClip"
    assert clip.get("Time") == "4"
    assert clip.find("CurrentStart").get("Value") == "4"
    assert clip.find("CurrentEnd").get("Value") == "12"
    assert clip.find("Loop/LoopEnd").get("Value") == "4"
    assert clip.find("Name").get("Value") == "c1"
    assert len(clip.findall("Notes/KeyTracks/KeyTrack")) == 3
    assert clip.find("ScaleInformation") is not None
    assert int(clip.find("Notes/NoteIdGenerator/NextId").get("Value")) == 4
    for note in clip.iter("MidiNoteEvent"):
        for attr in ("Time", "Duration"):
            value = float(note.get(attr))
            assert abs(value * A.GRID - round(value * A.GRID)) < 1e-6
    assert doc.validate() == []
    assert doc.audit() == []


def test_clip_events_stay_sorted_with_unique_ids():
    doc = new_doc()
    track = doc.tracks()[0]
    doc.add_clip(track, [midi_note(60, 0, 1)], name="second", start_bar=6, bars=2)
    doc.add_clip(track, [midi_note(62, 0, 1)], name="first", start_bar=2, bars=2)

    events = track.element.find(
        "DeviceChain/MainSequencer/ClipTimeable/ArrangerAutomation/Events")
    times = [float(c.get("Time")) for c in events]
    ids = [c.get("Id") for c in events]
    assert times == sorted(times)
    assert len(ids) == len(set(ids))


def test_clip_scale_dialect_is_copied():
    doc = new_doc()
    doc.root.find("ScaleInformation/Root").set("Value", "4")
    doc.root.find("ScaleInformation/Name").set("Value", "1")
    clip = doc.add_clip(doc.tracks()[0], [midi_note(60, 0, 1)], bars=1)

    scale = clip.find("ScaleInformation")
    assert scale is not None
    assert scale.find("Root").get("Value") == "4"
    assert scale.find("Name").get("Value") == "1"


def test_clear_clips():
    doc = new_doc()
    track = doc.tracks()[0]
    doc.add_clip(track, [midi_note(60, 0, 1)], bars=1)
    assert len(doc.clips(track)) == 1

    doc.clear_clips(track)

    assert doc.clips(track) == []


# --------------------------------------------------------------------------
# MPE
# --------------------------------------------------------------------------

def test_per_note_events_are_clamped_and_snapped():
    doc = new_doc()
    clip = doc.add_clip(doc.tracks()[0], [midi_note(60, 0, 1)], bars=1)

    lane = doc.add_per_note_events(clip, 1, -2, [(0.0, -9000), (2.0, 9000)])
    values = [float(e.get("Value")) for e in lane.findall("Events/PerNoteEvent")]
    offsets = [float(e.get("TimeOffset")) for e in lane.findall("Events/PerNoteEvent")]
    assert values == [-8192.0, 8191.0]
    assert max(offsets) <= 1.0
    assert "bad_cc" not in {p.code for p in doc.validate()}

    with pytest.raises(ValueError, match="dropped by Live"):
        doc.add_per_note_events(clip, 1, 0, [(0, 0)])


def test_three_mpe_dimensions_and_unique_list_ids():
    doc = new_doc()
    clip = doc.add_clip(doc.tracks()[0], [midi_note(60, 0, 1)], bars=1)
    doc.add_per_note_events(clip, 1, -2, [(0, 0), (0.5, 2048)])
    doc.add_per_note_events(clip, 1, -1, [(0, 0), (0.5, 96)])
    doc.add_per_note_events(clip, 1, 74, [(0, 0), (0.5, 64)])

    lists = clip.findall("Notes/PerNoteEventStore/EventLists/PerNoteEventList")
    assert {x.get("CC") for x in lists} == {"-2", "-1", "74"}
    assert len({x.get("Id") for x in lists}) == 3
    assert doc.validate() == []
    assert doc.audit() == []


def test_glissando_is_repeatable():
    doc = new_doc()
    clip = doc.add_clip(doc.tracks()[0], [midi_note(60, 0, 1), midi_note(67, 1, 1)], bars=2)

    assert doc.glissando(clip, bend_range=48) == 1
    assert doc.glissando(clip, bend_range=48) == 1

    lists = clip.findall("Notes/PerNoteEventStore/EventLists/PerNoteEventList")
    assert len(lists) == 1, "the previous bend lane is replaced, not duplicated"
    ids = [x.get("Id") for x in lists]
    assert len(ids) == len(set(ids))
    values = [float(e.get("Value")) for e in lists[0].findall("Events/PerNoteEvent")]
    assert all(-8192 <= value <= 8191 for value in values)
    assert doc.validate() == []
    assert doc.audit() == []


# --------------------------------------------------------------------------
# audio clips
# --------------------------------------------------------------------------

def _write_wav(path, seconds: float = 0.5, rate: int = 44100) -> None:
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(rate)
        fh.writeframes(struct.pack("<h", 0) * int(rate * seconds))


def test_add_audio_clip_reads_wav_duration(tmp_path):
    doc = new_doc()
    audio = doc.add_audio_track("AUDIO")
    sample = tmp_path / "loop.wav"
    _write_wav(sample, seconds=1.0)

    doc.set_tempo(120)
    clip = doc.add_audio_clip(audio, str(sample), name="loop")

    assert clip.tag == "AudioClip"
    assert clip.find("CurrentEnd").get("Value") == "2", "one second at 120 BPM is 2 beats"
    assert clip.find("SampleRef/FileRef/Path").get("Value") == str(sample)
    assert clip.find("SampleRef/FileRef/RelativePath").get("Value") == "loop.wav"
    assert clip.find("SampleRef/DefaultDuration").get("Value") == "44100"
    assert clip.find("SampleRef/DefaultSampleRate").get("Value") == "44100"
    assert clip.find("IsWarped").get("Value") == "false"
    assert doc.validate() == []
    assert doc.audit() == []


def test_add_audio_clip_requires_length_for_unknown_format(tmp_path):
    doc = new_doc()
    audio = doc.add_audio_track("AUDIO")
    sample = tmp_path / "loop.flac"
    sample.write_bytes(b"not really a flac")

    with pytest.raises(ValueError, match="length_beats"):
        doc.add_audio_clip(audio, str(sample))

    clip = doc.add_audio_clip(audio, str(sample), length_beats=8)
    assert clip.find("CurrentEnd").get("Value") == "8"


# --------------------------------------------------------------------------
# binary / malformed input
# --------------------------------------------------------------------------

def test_load_rejects_missing_liveset(tmp_path):
    path = tmp_path / "bad.als"
    path.write_bytes(A.dumps(A.XMLDECL + "<Ableton />"))

    with pytest.raises(ValueError, match="not a Live set"):
        LiveSet.load(str(path))


def test_summary_lists_tracks():
    doc = new_doc()
    doc.add_clip(doc.tracks()[0], [midi_note(60, 0, 1)], bars=1)

    summary = doc.summary()

    assert "MidiTrack 'MIDI'" in summary
    assert "clips=1" in summary


def test_extract_element():
    from liveset.document import extract_element

    xml = "<Ableton><LiveSet><Tracks /></LiveSet></Ableton>"
    assert extract_element(xml, "LiveSet") == "<LiveSet><Tracks /></LiveSet>"
    assert extract_element(xml, "Tracks") == "<Tracks />"
    with pytest.raises(ValueError, match="no <Nope>"):
        extract_element(xml, "Nope")


def test_minimal_tree_is_clean():
    root = minimal_tree()
    assert A.validate(root) == []
    assert A.audit(root) == []


def test_cloned_track_gets_empty_new_slots():
    doc = new_doc()
    track = doc.tracks()[0]
    slot = track.element.find("DeviceChain/MainSequencer/ClipSlotList/ClipSlot")
    session_clip = A.make_midi_clip(0, [(0, 1, 60, 100)], 4)
    slot.find("ClipSlot/Value").append(session_clip)
    assert A.clip_in_slot(track.element, 0) is session_clip
    ET.SubElement(doc.root.find("Scenes"), "Scene", {"Id": "1"})

    clone = doc.clone_track("MIDI", "COPY")

    slots = clone.element.findall("DeviceChain/MainSequencer/ClipSlotList/ClipSlot")
    assert len(slots) == 2
    assert slots[1].find("ClipSlot/Value/MidiClip") is None
