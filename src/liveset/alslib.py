#!/usr/bin/env python3
"""Low-level helpers for reading, writing and validating Ableton Live Sets.

An ``.als`` file is a gzip-compressed XML document.  This module handles the
container, the two Id namespaces, the time grid Live snaps to, and the
load-time invariants Live enforces silently.

Grounding for the checks and defaults:

* the serialisation schema Live ships in its application bundle (read through
  the optional ``ABLETON_SCHEMA_DIR`` setting, never required);
* observed output of Live 11 and Live 12;
* the public ``hoidn/sound`` handoff specifications (``als-container-v1``,
  ``live-set-structure-v1``, ``midi-note-storage-v4``,
  ``automation-envelopes-v2``).

Core invariant enforced here: only "target elements" (``AutomationTarget``,
``ModulationTarget``, ``*ModulationTarget``, ``ControllerTargets.N``,
``Pointee``) live in the GLOBAL Id space that ``NextPointeeId`` governs.
Everything else (Track Id, clip Id, ClipSlot Id, KeyTrack Id, device Id,
event Id, ...) is a local namespace.
"""

from __future__ import annotations

import gzip
import math
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from functools import lru_cache

# --------------------------------------------------------------------------
# 1. Container
# --------------------------------------------------------------------------

XMLDECL = '<?xml version="1.0" encoding="UTF-8"?>\n'


def load(path: str) -> str:
    """Read an .als (gzip) or a plain-XML .als and return decoded text."""
    with open(path, "rb") as fh:
        head = fh.read(2)
    if head == b"\x1f\x8b":
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            return fh.read()
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def dumps(xml: str) -> bytes:
    """Encode as Live does: single-member gzip, mtime 0, OS byte 3 (Unix).

    ``gzip.compress(mtime=0)`` writes XFL=2 for level 9 and OS=255.  Live writes
    ``1f 8b 08 00 00000000 00 03``, so both informational header bytes are
    rewritten to match.
    """
    raw = xml.encode("utf-8")
    blob = bytearray(gzip.compress(raw, compresslevel=9, mtime=0))
    blob[8] = 0  # XFL: no compression-level hint, as Live writes
    blob[9] = 3  # OS: Unix, as Live writes
    return bytes(blob)


def save(xml: str, path: str) -> None:
    with open(path, "wb") as fh:
        fh.write(dumps(xml))


# --------------------------------------------------------------------------
# 2. Id spaces
# --------------------------------------------------------------------------

#: Tags whose ``Id`` attribute is in the document-global space.
GLOBAL_ID_TAGS = {
    "AutomationTarget",
    "ModulationTarget",
    "Pointee",
    "VolumeModulationTarget",
    "TranspositionModulationTarget",
    "TransientEnvelopeModulationTarget",
    "GrainSizeModulationTarget",
    "FluxModulationTarget",
    "SampleOffsetModulationTarget",
    "ComplexProFormantsModulationTarget",
    "ComplexProEnvelopeModulationTarget",
}
GLOBAL_ID_RE = re.compile(r"^ControllerTargets\.\d+$")

#: Live snaps every note time, duration and per-note offset to 1/3,843,840 of a
#: beat (the MIDI tick grid at 960 PPQ x 4,004 ticks).  Writing values that are
#: not on it makes Live rewrite them on open, so a byte diff always churns.
GRID = 3_843_840.0

#: Children that are legitimately repeated.  Used only by ``audit``; the
#: authoritative rule is the schema member type (-1 list, -3 array).
LIST_CONTAINERS = frozenset({
    "Tracks", "Scenes", "Devices", "Events", "Sends", "Branches", "ReturnBranches",
    "ClipSlotList", "KeyTracks", "Envelopes", "AutomationLanes", "WarpMarkers",
    "UserOnsets", "SampleParts", "Slots", "Names", "ParameterList", "IdRefList",
    "NamedKeyMidiRemoteables", "ModulationConnections", "SendInfos", "TakeLanes",
    "Locators", "GroovePool", "Grooves", "MacroSnapshots", "TuningSystems",
    "TimeSignatures", "Notes", "SendsPre", "ExpressionLanes", "ContentLanes",
    "SavedWarpMarkersForStretched", "ControllerTargets", "ReturnChains", "Chains",
    "DevicePresets", "BranchPresets", "ReturnBranchPresets", "LinkedTrackGroups",
    "MacroVariations", "AutomationEnvelopes",
})


def is_global_id_tag(tag: str) -> bool:
    return tag in GLOBAL_ID_TAGS or bool(GLOBAL_ID_RE.match(tag))


def snap_time(x: float) -> float:
    """Snap a beat value to Live's 1/3,843,840 grid, half away from zero."""
    v = float(x) * GRID
    if v >= 0:
        return math.floor(v + 0.5) / GRID
    return math.ceil(v - 0.5) / GRID


def _int(value, default: int = 0) -> int:
    """int() that never raises on the empty/garbage values found in the wild."""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _float(value, default: float = 0.0) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def global_ids(root: ET.Element) -> list[int]:
    out = []
    for el in root.iter():
        if is_global_id_tag(el.tag):
            raw = el.get("Id")
            if raw is not None:
                out.append(_int(raw))
    return out


def next_free_list_id(container: ET.Element) -> int:
    """Next unused ``Id`` among a container's children (list-item namespace)."""
    used = {_int(c.get("Id"))
            for c in container if c.get("Id") is not None and str(c.get("Id")).lstrip("-").isdigit()}
    return max(used | {-1}) + 1


def max_global_id(root: ET.Element) -> int:
    ids = global_ids(root)
    return max(ids) if ids else 0


def _next_pointee_element(root: ET.Element) -> ET.Element | None:
    """``NextPointeeId`` whether ``root`` is <Ableton> or <LiveSet>."""
    el = root.find("LiveSet/NextPointeeId")
    if el is None and root.tag == "LiveSet":
        el = root.find("NextPointeeId")
    return el


class IdAllocator:
    """Hands out document-global ids. Live keeps NextPointeeId == max id + 1."""

    def __init__(self, root: ET.Element):
        self.root = root
        used = global_ids(root)
        self.next = max(used) + 1 if used else 1
        # honour a higher NextPointeeId if the file already declares one
        nxt = _next_pointee_element(root)
        if nxt is not None and nxt.get("Value"):
            self.next = max(self.next, _int(nxt.get("Value"), 1))

    def take(self) -> int:
        value = self.next
        self.next += 1
        return value

    def commit(self) -> None:
        nxt = _next_pointee_element(self.root)
        if nxt is None:
            raise ValueError("document has no LiveSet/NextPointeeId")
        nxt.set("Value", str(self.next))


# --------------------------------------------------------------------------
# 3. Document lookup helpers
# --------------------------------------------------------------------------

TRACK_TAGS = ("MidiTrack", "AudioTrack", "ReturnTrack", "GroupTrack")

#: Live 12 renamed the song's master track element; Live 11 still writes
#: ``<MasterTrack>``.  Order matters: 12.x is the common case.
MASTER_TRACK_TAGS = ("MainTrack", "MasterTrack")


def live_set(root: ET.Element) -> ET.Element:
    ls = root.find("LiveSet")
    if ls is None:
        raise ValueError("no LiveSet element")
    return ls


def _as_live_set(root: ET.Element) -> ET.Element | None:
    """Accept ``<Ableton>``, ``<LiveSet>`` or anything that contains a LiveSet."""
    if root.tag == "LiveSet":
        return root
    ls = root.find("LiveSet")
    if ls is not None:
        return ls
    return None


def master_track(root: ET.Element) -> ET.Element | None:
    """The song's master track: ``MainTrack`` (12.x) or ``MasterTrack`` (11.x).

    Accepts either the ``<Ableton>`` root or a ``<LiveSet>``.  Every writer that
    touches master tempo, devices, volume or automation must go through this:
    hard-coding ``MainTrack`` silently fails on Live 11 files.
    """
    ls = _as_live_set(root)
    if ls is None:
        return None
    for tag in MASTER_TRACK_TAGS:
        el = ls.find(tag)
        if el is not None:
            return el
    return None


def master_track_tag(root: ET.Element) -> str | None:
    """``"MainTrack"``, ``"MasterTrack"`` or None."""
    el = master_track(root)
    return el.tag if el is not None else None


def master_mixer(root: ET.Element) -> ET.Element | None:
    mt = master_track(root)
    return mt.find("DeviceChain/Mixer") if mt is not None else None


def master_devices(root: ET.Element) -> ET.Element | None:
    mt = master_track(root)
    return mt.find("DeviceChain/DeviceChain/Devices") if mt is not None else None


def tracks(root: ET.Element) -> list[ET.Element]:
    container = live_set(root).find("Tracks")
    return list(container) if container is not None else []


def devices(track: ET.Element) -> ET.Element:
    """The <Devices> list of a track (creating it if absent)."""
    chain = track.find("DeviceChain/DeviceChain")
    if chain is None:
        raise ValueError("track has no DeviceChain/DeviceChain")
    devs = chain.find("Devices")
    if devs is None:
        devs = ET.SubElement(chain, "Devices")
    return devs


def session_slots(track: ET.Element) -> list[ET.Element]:
    return list(track.findall("DeviceChain/MainSequencer/ClipSlotList/ClipSlot"))


def clip_in_slot(track: ET.Element, scene: int) -> ET.Element | None:
    slots = session_slots(track)
    if scene >= len(slots):
        return None
    return slots[scene].find("ClipSlot/Value/MidiClip") or slots[scene].find(
        "ClipSlot/Value/AudioClip"
    )


# --------------------------------------------------------------------------
# 3b. Group routing
# --------------------------------------------------------------------------

def group_tracks(root: ET.Element) -> list[ET.Element]:
    ls = _as_live_set(root)
    if ls is None or ls.find("Tracks") is None:
        return []
    return [t for t in ls.find("Tracks") if t.tag == "GroupTrack"]


def set_group_routing(track: ET.Element, group_id: int | None,
                      live_set: ET.Element | None = None) -> None:
    """Point a track at a group (or back at the master) consistently.

    Live stores group membership twice: ``TrackGroupId`` on the track and
    ``DeviceChain/AudioOutputRouting/Target=AudioOut/GroupTrack`` with
    ``UpperDisplayString=Group``.  Writing only ``TrackGroupId`` leaves a track
    whose id claims a group while its audio still goes elsewhere.

    ``group_id=None`` or a negative value ungroups: ``TrackGroupId=-1``,
    ``Target=AudioOut/Main``, ``UpperDisplayString=Master``.  When ``live_set``
    is supplied the id is checked against the existing GroupTracks, so a typo
    cannot create a dangling group reference.
    """
    gid = -1 if group_id is None else int(group_id)
    if gid >= 0 and live_set is not None:
        ids = {g.get("Id") for g in group_tracks(live_set)}
        if str(gid) not in ids:
            raise ValueError(f"no GroupTrack with Id {gid} in this set")

    routing = track.find("DeviceChain/AudioOutputRouting")
    if routing is None and gid >= 0:
        raise ValueError(f"<{track.tag}> has no AudioOutputRouting to group")

    el = track.find("TrackGroupId")
    if el is None:
        el = ET.Element("TrackGroupId")
        # keep the track's schema order: TrackGroupId sits before TrackUnfolded
        pos = len(track)
        for i, child in enumerate(list(track)):
            if child.tag in ("TrackUnfolded", "DevicesListWrapper"):
                pos = i
                break
        track.insert(pos, el)
    el.set("Value", str(gid))

    if routing is None:
        return

    target = routing.find("Target")
    if target is None:
        target = ET.SubElement(routing, "Target")
    upper = routing.find("UpperDisplayString")
    if upper is None:
        upper = ET.SubElement(routing, "UpperDisplayString")
    lower = routing.find("LowerDisplayString")
    if lower is None:
        lower = ET.SubElement(routing, "LowerDisplayString")
    if gid >= 0:
        target.set("Value", "AudioOut/GroupTrack")
        upper.set("Value", "Group")
    else:
        target.set("Value", "AudioOut/Main")
        upper.set("Value", "Master")
    lower.set("Value", "")


def group_routing_mismatch(track: ET.Element) -> str | None:
    """Describe an inconsistent group routing, or None when it agrees.

    A track belongs to a group iff ``TrackGroupId >= 0``; it must then output to
    ``AudioOut/GroupTrack`` with ``UpperDisplayString=Group``.  An ungrouped
    track must not claim the group output.
    """
    g = track.find("TrackGroupId")
    gv = g.get("Value", "-1") if g is not None else "-1"
    routing = track.find("DeviceChain/AudioOutputRouting")
    target = routing.find("Target") if routing is not None else None
    tv = target.get("Value") if target is not None else None
    if gv not in ("-1", "-2", ""):
        if tv != "AudioOut/GroupTrack":
            return f"TrackGroupId={gv} but output is {tv!r} (expected AudioOut/GroupTrack)"
    elif tv == "AudioOut/GroupTrack":
        return "output is AudioOut/GroupTrack but TrackGroupId says ungrouped"
    return None


def _ancestor_group_ids(track: ET.Element, by_id: dict[str, ET.Element]) -> set[str]:
    """Every group id this track belongs to, at any nesting depth."""
    out: set[str] = set()
    cur = track
    seen: set[str] = set()
    while cur is not None:
        g = cur.find("TrackGroupId")
        gv = g.get("Value", "-1") if g is not None else "-1"
        if gv in ("-1", "-2", "") or gv in seen:
            break
        seen.add(gv)
        out.add(gv)
        cur = by_id.get(gv)
    return out


def place_track_after_group(track: ET.Element, live_set: ET.Element,
                            group_id: int) -> bool:
    """Move ``track`` inside its group's contiguous block in ``Tracks``.

    Live requires a group track to appear before its members, and every member
    to sit inside the group's contiguous block ("Track grouping corrupt"
    otherwise).  Returns True when the list was changed.
    """
    ls = _as_live_set(live_set)
    container = ls.find("Tracks") if ls is not None else None
    if container is None:
        return False
    tracks = list(container)
    try:
        ti = next(i for i, t in enumerate(tracks) if t is track)
    except StopIteration:
        return False
    gi = next((i for i, t in enumerate(tracks)
               if t.tag == "GroupTrack" and t.get("Id") == str(group_id)), None)
    if gi is None:
        return False
    by_id = {t.get("Id"): t for t in tracks if t.get("Id") is not None}
    gid = str(group_id)
    block_end = gi
    for j in range(gi + 1, len(tracks)):
        if gid not in _ancestor_group_ids(tracks[j], by_id):
            break
        block_end = j
    if ti == block_end:
        return False
    insert_at = block_end + 1
    container.remove(track)
    if ti < insert_at:
        insert_at -= 1
    container.insert(insert_at, track)
    return True


# --------------------------------------------------------------------------
# 4. Track cloning with global-id remap
# --------------------------------------------------------------------------

def clone_track(track: ET.Element, ids: IdAllocator, new_track_id: int) -> ET.Element:
    """Deep-copy a track and give every global id a fresh value.

    Local ids (device Id, clip Id, ClipSlot Id, KeyTrack Id, event Id,
    TrackSendHolder Id) are deliberately left alone: they are namespaced to the
    track or to their list, and reuse across tracks is what Live itself does.

    PointeeId references inside the same track are remapped through the same
    table, so the copy's envelopes keep pointing at the copy's own targets.
    """
    clone = ET.fromstring(ET.tostring(track, encoding="utf-8"))
    clone.set("Id", str(new_track_id))

    remap: dict[str, str] = {}
    # A duplicated old id cannot be remapped unambiguously: every element with
    # it gets a fresh id, but a reference to it would point at an arbitrary one.
    # Only ids that occur once inside the subtree are safe to rewrite.
    occurrences: dict[str, int] = {}
    for el in clone.iter():
        if is_global_id_tag(el.tag) and el.get("Id") is not None:
            occurrences[el.get("Id")] = occurrences.get(el.get("Id"), 0) + 1
    for el in clone.iter():
        if is_global_id_tag(el.tag):
            old = el.get("Id")
            if old is not None:
                new = str(ids.take())
                if occurrences.get(old) == 1 and old != "0":
                    remap[old] = new
                el.set("Id", new)

    # rename references that live in a value attribute rather than an Id
    for el in clone.iter("PointeeId"):
        old = el.get("Value")
        if old in remap:
            el.set("Value", remap[old])
    for el in clone.iter("Pointee"):
        old = el.get("Id")
        if old in remap:
            el.set("Id", remap[old])
    return clone


# --------------------------------------------------------------------------
# 5. Building musical content
# --------------------------------------------------------------------------

def _value(parent: ET.Element, tag: str, value) -> ET.Element:
    el = ET.SubElement(parent, tag)
    el.set("Value", _num(value))
    return el


def make_midi_clip(
    clip_id: int,
    notes: list[tuple[float, float, int, int]],
    length: float,
    *,
    name: str = "",
    color: int = 1,
    loop_start: float = 0.0,
    loop_end: float | None = None,
    arrangement_start: float | None = None,
) -> ET.Element:
    """Build a MidiClip.

    notes: (start_beats, duration_beats, midi_key, velocity)
    length: clip extent in beats. For a session clip this is the loop length and
            Time/CurrentStart are 0.  For an arrangement clip pass
            ``arrangement_start`` and the clip is placed at that beat with
            CurrentStart == Time and CurrentEnd == Time + length, which is the
            invariant Live writes on every real arrangement clip.
    """
    loop_end = length if loop_end is None else loop_end
    start = 0.0 if arrangement_start is None else float(arrangement_start)
    clip = ET.Element("MidiClip", {"Id": str(clip_id), "Time": _num(start)})
    _value(clip, "LomId", 0)
    _value(clip, "LomIdView", 0)
    _value(clip, "CurrentStart", start)
    _value(clip, "CurrentEnd", start + length)

    loop = ET.SubElement(clip, "Loop")
    _value(loop, "LoopStart", loop_start)
    _value(loop, "LoopEnd", loop_end)
    _value(loop, "StartRelative", 0)
    _value(loop, "LoopOn", "true")
    _value(loop, "OutMarker", loop_end)
    _value(loop, "HiddenLoopStart", 0)
    _value(loop, "HiddenLoopEnd", 4)

    _value(clip, "Name", name)
    _value(clip, "Annotation", "")
    _value(clip, "Color", color)
    _value(clip, "LaunchMode", 0)
    _value(clip, "LaunchQuantisation", 0)

    ts = ET.SubElement(clip, "TimeSignature")
    tss = ET.SubElement(ts, "TimeSignatures")
    rts = ET.SubElement(tss, "RemoteableTimeSignature", {"Id": "0"})
    _value(rts, "Numerator", 4)
    _value(rts, "Denominator", 4)
    _value(rts, "Time", 0)

    ET.SubElement(ET.SubElement(clip, "Envelopes"), "Envelopes")

    stp = ET.SubElement(clip, "ScrollerTimePreserver")
    _value(stp, "LeftTime", 0)
    _value(stp, "RightTime", length)
    ts_sel = ET.SubElement(clip, "TimeSelection")
    _value(ts_sel, "AnchorTime", 0)
    _value(ts_sel, "OtherTime", 0)

    for tag, val in (
        ("Legato", "false"), ("Ram", "false"),
    ):
        _value(clip, tag, val)
    ET.SubElement(ET.SubElement(clip, "GrooveSettings"), "GrooveId").set("Value", "-1")
    _value(clip, "Disabled", "false")
    _value(clip, "VelocityAmount", 0)

    follow = ET.SubElement(clip, "FollowAction")
    for tag, val in (
        ("FollowTime", 4), ("IsLinked", "true"), ("LoopIterations", 1),
        ("FollowActionA", 4), ("FollowActionB", 0), ("FollowChanceA", 100),
        ("FollowChanceB", 0), ("JumpIndexA", 1), ("JumpIndexB", 1),
        ("FollowActionEnabled", "false"),
    ):
        _value(follow, tag, val)

    grid = ET.SubElement(clip, "Grid")
    for tag, val in (
        ("FixedNumerator", 1), ("FixedDenominator", 16), ("GridIntervalPixel", 20),
        ("Ntoles", 2), ("SnapToGrid", "true"), ("Fixed", "true"),
    ):
        _value(grid, tag, val)

    _value(clip, "FreezeStart", 0)
    _value(clip, "FreezeEnd", 0)
    _value(clip, "IsWarped", "true")
    _value(clip, "TakeId", 1)

    notes_el = ET.SubElement(clip, "Notes")
    key_tracks = ET.SubElement(notes_el, "KeyTracks")
    by_key: dict[int, list[tuple[float, float, int, int]]] = {}
    for n in notes:
        by_key.setdefault(n[2], []).append(n)
    note_id = 1
    for key in sorted(by_key):
        kt = ET.SubElement(key_tracks, "KeyTrack", {"Id": str(len(key_tracks))})
        kt_notes = ET.SubElement(kt, "Notes")
        for start_b, dur, _k, vel in sorted(by_key[key]):
            ET.SubElement(
                kt_notes,
                "MidiNoteEvent",
                {
                    "Time": _num(snap_time(start_b)), "Duration": _num(snap_time(dur)),
                    "Velocity": str(int(min(max(vel, 1), 127))),
                    "VelocityDeviation": "0",
                    "OffVelocity": "64", "Probability": "1",
                    "IsEnabled": "true", "NoteId": str(note_id),
                },
            )
            note_id += 1
        _value(kt, "MidiKey", key)

    pnes = ET.SubElement(notes_el, "PerNoteEventStore")
    ET.SubElement(pnes, "EventLists")
    ET.SubElement(notes_el, "NoteProbabilityGroups")
    _value(ET.SubElement(notes_el, "ProbabilityGroupIdGenerator"), "NextId", 1)
    _value(ET.SubElement(notes_el, "NoteIdGenerator"), "NextId", note_id)
    return clip


def add_per_note_events(
    clip: ET.Element,
    note_id: int,
    cc: int,
    events: list[tuple[float, float]],
    list_id: int | None = None,
) -> ET.Element:
    """Append one PerNoteEventList (one note x one expression dimension).

    cc  -2  per-note pitch bend, Value in [-8192, 8191]
    cc  -1  per-note pressure,    Value in [0, 127]
    cc  74  per-note slide (MPE Y axis / CC74), Value in [0, 127]
    cc 1..31 or 33..119  ordinary MIDI CC. 0, 32, 120..128 are rejected on load.

    events: (TimeOffset_beats_from_note_start, Value).  Offsets are snapped to
    Live's 1/3,843,840 grid and clamped to the note's own duration, because Live
    deletes anything outside [0, Duration] on open.  ``list_id`` defaults to the
    next free id in the clip's EventLists.
    """
    store = clip.find("Notes/PerNoteEventStore/EventLists")
    if store is None:
        raise ValueError("clip has no Notes/PerNoteEventStore/EventLists")
    if cc == 0 or cc == 32 or 120 <= cc <= 128 or not (-2 <= cc <= 128):
        raise ValueError(f"CC {cc} is dropped by Live on load")
    if list_id is None:
        list_id = next_free_list_id(store)
    lo, hi = (-8192.0, 8191.0) if cc == -2 else (0.0, 127.0)
    duration = _note_duration(clip, note_id)
    evs: list[tuple[float, float]] = []
    for offset, value in events:
        off = snap_time(float(offset))
        if off < 0:
            off = 0.0
        if duration is not None and off > duration:
            off = snap_time(duration)
        evs.append((off, min(max(float(value), lo), hi)))
    evs.sort(key=lambda x: x[0])
    lst = ET.SubElement(
        store, "PerNoteEventList",
        {"Id": str(list_id), "NoteId": str(note_id), "CC": str(cc)},
    )
    events_el = ET.SubElement(lst, "Events")
    for offset, value in evs:
        ET.SubElement(events_el, "PerNoteEvent",
                      {"TimeOffset": _num(offset), "Value": _num(value)})
    return lst


def _note_duration(clip: ET.Element, note_id: int) -> float | None:
    """Duration of the note with this NoteId in the clip, if it exists."""
    for note in clip.iter("MidiNoteEvent"):
        if _int(note.get("NoteId")) == note_id:
            return _float(note.get("Duration"))
    return None


def make_automation_envelope(
    envelope_id: int,
    target_id: int,
    events: list[tuple[float, float]],
    *,
    kind: str = "FloatEvent",
) -> ET.Element:
    """Build an AutomationEnvelope (track) or the inner half of a ClipEnvelope.

    events: (beat, value). The first event of any envelope with >= 2 events MUST
    be at -63072000 or 0 or Live refuses the document on open.
    """
    env = ET.Element("AutomationEnvelope", {"Id": str(envelope_id)})
    tgt = ET.SubElement(env, "EnvelopeTarget")
    _value(tgt, "PointeeId", target_id)
    auto = ET.SubElement(env, "Automation")
    evs = ET.SubElement(auto, "Events")
    for i, (time, value) in enumerate(events):
        ET.SubElement(
            evs, kind, {"Id": str(i), "Time": _num(time), "Value": _num(value)}
        )
    tstate = ET.SubElement(auto, "AutomationTransformViewState")
    _value(tstate, "IsTransformPending", "false")
    ET.SubElement(tstate, "TimeAndValueTransforms")
    return env


def make_clip_envelope(envelope_id: int, target_id: int, events) -> ET.Element:
    env = make_automation_envelope(envelope_id, target_id, events)
    env.tag = "ClipEnvelope"
    loop_slot = ET.SubElement(env, "LoopSlot")
    ET.SubElement(loop_slot, "Value")
    stp = ET.SubElement(env, "ScrollerTimePreserver")
    _value(stp, "LeftTime", 0)
    _value(stp, "RightTime", 0)
    return env


def _num(x: float) -> str:
    """Live writes shortest round-trip decimal text for doubles."""
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, str):
        return x
    if isinstance(x, int):
        return str(x)
    if x == int(x):
        return str(int(x))
    return repr(float(x))


# --------------------------------------------------------------------------
# 6. Element paths (for human-readable problem locations)
# --------------------------------------------------------------------------

class PathIndex:
    """Maps elements to a document-rooted, XPath-like path.

    The index is built once per validation pass.  A 1-based sibling index is
    appended only when the parent holds more than one child with that tag, so
    the common path stays short.
    """

    def __init__(self, root: ET.Element):
        self.root = root
        self._parents = {child: parent for parent in root.iter() for child in parent}

    def path(self, el: ET.Element | None) -> str:
        if el is None:
            return ""
        parts: list[str] = []
        cur: ET.Element | None = el
        while cur is not None:
            tag = cur.tag if isinstance(cur.tag, str) else "?"
            parent = self._parents.get(cur)
            if parent is not None and isinstance(cur.tag, str):
                same = [c for c in parent if c.tag == cur.tag]
                if len(same) > 1:
                    tag += f"[{same.index(cur) + 1}]"
            parts.append(tag)
            cur = parent
        return "/".join(reversed(parts))


def _add(out: list[Problem], paths: PathIndex, code: str, detail: str,
         el: ET.Element | None = None) -> None:
    out.append(Problem(code=code, detail=detail, path=paths.path(el)))


# --------------------------------------------------------------------------
# 7. Validator: the refusals documented for Live 12.4.x
# --------------------------------------------------------------------------

@dataclass
class Problem:
    """One validator or audit finding.

    ``code`` is a stable machine-readable identifier, ``detail`` is the human
    message and ``path`` is the element the problem was found on (empty when
    the problem is about the document as a whole).
    """

    code: str
    detail: str
    path: str = ""

    def __str__(self) -> str:
        return " ".join(part for part in (self.code, self.path, self.detail) if part)


def validate(root: ET.Element) -> list[Problem]:
    """Live's documented load-time *refusals*, in one pass.

    Every check here has been negative-tested against real sets with zero false
    positives, so a clean result is safe to save.  Conditions that Live
    tolerates (it repairs or silently drops data instead of refusing) live in
    ``audit()`` - keeping them out of ``validate`` means ``LiveSet.save`` never
    refuses a set Live itself would open.
    """
    out: list[Problem] = []
    paths = PathIndex(root)
    ls = root.find("LiveSet")
    if ls is None:
        _add(out, paths, "no_liveset", "root has no LiveSet", root)
        return out

    # Live 12 renamed MasterTrack to MainTrack.  A <MasterTrack> is only legal
    # when the document declares an 11.x schema; every 12.x set must use
    # <MainTrack>.  Refusing 11.x here would make save(validate=True)
    # impossible for real Live 11 files.
    minor = str(root.get("MinorVersion") or "")
    is_live11 = minor.startswith("11.")
    main = ls.find("MainTrack")
    master = ls.find("MasterTrack")
    if master is not None and not is_live11:
        _add(out, paths, "master_track",
             "12.x set holds <MasterTrack>; it must be <MainTrack>", master)
    if main is not None and master is not None:
        _add(out, paths, "master_track_conflict",
             "LiveSet holds both <MainTrack> and <MasterTrack>", ls)
    if main is None and master is None:
        _add(out, paths, "master_track_missing",
             "LiveSet holds neither <MainTrack> nor <MasterTrack>", ls)

    nxt_el = ls.find("NextPointeeId")
    nxt_val = nxt_el.get("Value") if nxt_el is not None else None
    if nxt_el is None or nxt_val is None:
        _add(out, paths, "next_pointee_missing",
             "NextPointeeId absent or without Value", nxt_el if nxt_el is not None else ls)
        nxt = None
    else:
        nxt = _int(nxt_val, -1)

    # --- ids ------------------------------------------------------------
    targets: dict[int, str] = {}
    for el in root.iter():
        if is_global_id_tag(el.tag):
            raw = el.get("Id")
            if raw is None:
                _add(out, paths, "target_id_missing", f"<{el.tag}> has no Id", el)
                continue
            if not str(raw).lstrip("-").isdigit():
                _add(out, paths, "target_id_not_int",
                     f"<{el.tag}> Id={raw!r} is not an integer", el)
                continue
            i = int(raw)
            if i == 0:
                _add(out, paths, "target_id_zero", f"<{el.tag}> has Id 0", el)
            if i in targets:
                _add(out, paths, "duplicate_target_id",
                     f"Id {i} used by <{targets[i]}> and <{el.tag}>", el)
            targets[i] = el.tag

    if targets and nxt is not None and nxt <= max(targets):
        _add(out, paths, "next_pointee_too_low",
             f"NextPointeeId {nxt} <= max target id {max(targets)}", nxt_el)

    # orphan PointeeId
    for el in root.iter("PointeeId"):
        val = _int(el.get("Value"), 0)
        if val == 0:
            _add(out, paths, "pointee_zero",
                 "PointeeId 0 (envelope will be dropped)", el)
        elif val not in targets:
            _add(out, paths, "orphan_pointee",
                 f"PointeeId {val} names no target element", el)

    # --- track list -----------------------------------------------------
    trs = ls.find("Tracks")
    if trs is None or len(trs) == 0:
        _add(out, paths, "no_tracks", "Tracks empty or absent",
             trs if trs is not None else ls)
    else:
        seen_return = False
        player = 0
        track_ids: dict[str, str] = {}
        groups: dict[str, int] = {}
        for tr in trs:
            if tr.tag not in TRACK_TAGS:
                _add(out, paths, "unknown_track_kind",
                     f"Tracks holds <{tr.tag}>", tr)
                continue
            if tr.get("Id") is None:
                _add(out, paths, "track_id_missing", f"<{tr.tag}> has no Id", tr)
            elif tr.get("Id") in track_ids:
                _add(out, paths, "duplicate_track_id",
                     f"track Id {tr.get('Id')} repeated", tr)
            else:
                track_ids[tr.get("Id")] = tr.tag
            if tr.tag == "GroupTrack" and tr.get("Id") is not None:
                groups[tr.get("Id")] = 0
            if tr.tag == "ReturnTrack":
                seen_return = True
            else:
                player += 1
                if seen_return:
                    _add(out, paths, "player_after_return",
                         "a player track follows a return track", tr)
        if player == 0:
            _add(out, paths, "no_player_track",
                 "no audio/MIDI/group track", trs)

        # TrackGroupId must name a group that exists, a group with no members
        # is "Empty track group", and a member must sit inside its group's
        # contiguous block ("Track grouping corrupt").
        positions = {tr.get("Id"): i for i, tr in enumerate(trs)}
        by_id = {tr.get("Id"): tr for tr in trs if tr.get("Id") is not None}
        for tr in trs:
            g = tr.find("TrackGroupId")
            if g is None or tr.tag not in TRACK_TAGS:
                continue
            gv = g.get("Value", "-1")
            if gv in ("-1", "-2", ""):
                continue
            if gv not in groups:
                _add(out, paths, "track_group_orphan",
                     f"track {tr.get('Id')} -> missing group {gv}", tr)
            else:
                groups[gv] = groups.get(gv, 0) + 1
                gi = positions.get(gv, 0)
                ti = positions.get(tr.get("Id"), 0)
                in_block = (gi < ti and all(
                    gv in _ancestor_group_ids(t, by_id) for t in trs[gi + 1:ti]))
                if not in_block:
                    _add(out, paths, "group_order",
                         f"group {gv} does not precede member track "
                         f"{tr.get('Id')} in one contiguous block; Live reports "
                         "'Track grouping corrupt'", tr)
        for gid, members in groups.items():
            if members == 0:
                _add(out, paths, "empty_group",
                     f"group track {gid} has no member tracks", by_id.get(gid))

    # --- scenes / slots / freeze slots ----------------------------------
    scenes = len(list(ls.find("Scenes"))) if ls.find("Scenes") is not None else 0
    if trs is not None:
        for tr in trs:
            if tr.tag not in ("MidiTrack", "AudioTrack"):
                continue
            sess = len(tr.findall("DeviceChain/MainSequencer/ClipSlotList/ClipSlot"))
            frz = len(tr.findall("DeviceChain/FreezeSequencer/ClipSlotList/ClipSlot"))
            if sess != frz:
                _add(out, paths, "freeze_slot_count",
                     f"track {tr.get('Id')}: {sess} session slots vs {frz} freeze slots",
                     tr)
            if scenes and sess != scenes:
                _add(out, paths, "scene_slot_count",
                     f"track {tr.get('Id')}: {sess} session slots vs {scenes} scenes",
                     tr)

    # --- sends ----------------------------------------------------------
    n_returns = len(trs.findall("ReturnTrack")) if trs is not None else 0
    if trs is not None:
        for tr in trs:
            sends = tr.findall("DeviceChain/Mixer/Sends/TrackSendHolder")
            if len(sends) > n_returns:
                _add(out, paths, "too_many_sends",
                     f"track {tr.get('Id')}: {len(sends)} sends > {n_returns} returns",
                     tr)

    # --- envelopes ------------------------------------------------------
    for env in root.iter():
        if env.tag not in ("AutomationEnvelope", "ClipEnvelope"):
            continue
        evs = env.find("Automation/Events")
        children = list(evs) if evs is not None else []
        if env.tag == "ClipEnvelope" and len(children) == 0:
            _add(out, paths, "empty_clip_envelope",
                 "ClipEnvelope with no events is refused", env)
        if len(children) >= 2:
            first = children[0].get("Time")
            if first not in ("-63072000", "0", "-0"):
                if _float(first, 1.0) not in (-63072000.0, 0.0):
                    _add(out, paths, "first_event_time",
                         f"envelope Id {env.get('Id')} first event Time={first} "
                         "(must be -63072000 or 0)", env)

    # --- notes ----------------------------------------------------------
    for clip in root.iter():
        if clip.tag not in ("MidiClip", "AudioClip"):
            continue
        seen_notes: set[int] = set()
        for note in clip.iter("MidiNoteEvent"):
            nid = _int(note.get("NoteId"), 0)
            if nid:
                if nid in seen_notes:
                    _add(out, paths, "duplicate_note_id",
                         f"NoteId {nid} repeated in clip", note)
                seen_notes.add(nid)
        note_ids = {_int(n.get("NoteId"), 0) for n in clip.iter("MidiNoteEvent")}
        pairs: set[tuple[int, int]] = set()
        for lst in clip.iter("PerNoteEventList"):
            cc = _int(lst.get("CC"), 0)
            nid = _int(lst.get("NoteId"), 0)
            if nid == 0 or nid not in note_ids:
                _add(out, paths, "dangling_note_list",
                     f"PerNoteEventList NoteId {nid} matches no note", lst)
            if cc == 0 or cc == 32 or 120 <= cc <= 128 or not (-2 <= cc <= 128):
                _add(out, paths, "bad_cc",
                     f"PerNoteEventList CC={cc} is dropped on load", lst)
            if (nid, cc) in pairs:
                _add(out, paths, "duplicate_note_cc",
                     f"NoteId {nid} CC {cc} listed twice", lst)
            pairs.add((nid, cc))

        # KeyTrack: ids unique per clip, and Notes may only hold MidiNoteEvent
        kt_ids: set[str] = set()
        for kt in clip.findall("Notes/KeyTracks/KeyTrack"):
            kid = kt.get("Id")
            if kid is not None:
                if kid in kt_ids:
                    _add(out, paths, "duplicate_key_track_id",
                         f"KeyTrack Id {kid} repeated", kt)
                kt_ids.add(kid)
            for child in kt.findall("Notes/*"):
                if child.tag != "MidiNoteEvent":
                    _add(out, paths, "key_track_child",
                         f"KeyTrack/Notes holds <{child.tag}>", child)

    # --- list-item ids --------------------------------------------------
    # Every repeated-item list has its own id space; a duplicate within one
    # list is "non-unique list ids" and refuses the set.  Track ids are handled
    # above with a more specific message.
    for parent in root.iter():
        if parent.tag in ("Tracks", "Scenes"):
            continue
        seen: dict[str, str] = {}
        for child in parent:
            raw = child.get("Id")
            if raw is None:
                continue
            if raw in seen:
                _add(out, paths, "duplicate_list_id",
                     f"<{parent.tag}> holds Id {raw} twice "
                     f"(<{seen[raw]}> and <{child.tag}>)", child)
            else:
                seen[raw] = child.tag

    # Rack branch lists are slot lists: Live refuses a set whose branch has no
    # `Id` with "Not all list members have Ids" (proven on a converted .adg).
    for holder in root.iter():
        if holder.tag not in ("Branches", "ReturnBranches"):
            continue
        for child in holder:
            if child.get("Id") is None:
                _add(out, paths, "branch_id_missing",
                     f"<{holder.tag}> member <{child.tag}> has no Id", child)
    return out


# --------------------------------------------------------------------------
# 8. Audit: the silent-damage class (Live repairs instead of refusing)
# --------------------------------------------------------------------------

#: Optional directory holding Live's shipped ``<version>.txt`` schema files.
#: Unset by default: nothing outside the schema-aware helpers needs Live
#: installed.  Set ``ABLETON_SCHEMA_DIR`` to enable schema introspection.
SCHEMA_DIR = os.environ.get("ABLETON_SCHEMA_DIR") or None
_SCHEMA_VERSION_RE = re.compile(r"^(\d+)\.(\d+)_(\d+)$")


def _schema_dir(schema_dir: str | None = None) -> str | None:
    """Resolve an explicit schema directory, else ``ABLETON_SCHEMA_DIR``."""
    if schema_dir is not None:
        return schema_dir or None
    return SCHEMA_DIR


def schema_version_key(version: str | None) -> tuple[int, int, int] | None:
    """``"12.0_12300"`` -> ``(12, 0, 12300)``; None for anything else."""
    if not version:
        return None
    m = _SCHEMA_VERSION_RE.match(str(version))
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def installed_schema_versions(schema_dir: str | None = None) -> list[str]:
    """Every schema shipped with the installed Live, oldest first.

    Returns an empty list when no schema directory is configured or readable.
    """
    directory = _schema_dir(schema_dir)
    if not directory or not os.path.isdir(directory):
        return []
    out = [f[:-4] for f in os.listdir(directory)
           if f.endswith(".txt") and schema_version_key(f[:-4]) is not None]
    return sorted(out, key=lambda v: schema_version_key(v) or (0, 0, 0))


def newest_schema_version(schema_dir: str | None = None) -> str | None:
    versions = installed_schema_versions(schema_dir)
    return versions[-1] if versions else None


def schema_openable(version: str | None, schema_dir: str | None = None) -> bool:
    """Can the installed Live open a document declaring this MinorVersion?

    True when the version is known to be <= the newest shipped schema, or when
    the schema directory is unavailable (nothing to compare against).
    """
    versions = installed_schema_versions(schema_dir)
    key = schema_version_key(version)
    if not versions or key is None:
        return True
    newest = schema_version_key(versions[-1])
    return newest is None or key <= newest


def schema_tags(version: str | None,
                schema_dir: str | None = None) -> set[str] | None:
    """Every element name that occurs anywhere in this schema, or None."""
    directory = _schema_dir(schema_dir)
    if not version or not directory:
        return None
    return _schema_tags_cached(version, os.path.join(directory, version + ".txt"))


@lru_cache(maxsize=4)
def _schema_tags_cached(version: str, path: str) -> set[str] | None:
    if not os.path.exists(path):
        return None
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return None
    tags = {cls.tag for cls in root if isinstance(cls.tag, str)}
    for cls in root:
        if not isinstance(cls.tag, str):
            continue
        tags.update(m.tag for m in cls if isinstance(m.tag, str))
    return tags


#: Elements added after 12.0_12049.  Used only when the target schema file is
#: missing, so a track copied from the 12.3 template never injects 12.3 members
#: into an older document.
POST_12049_TAGS = frozenset({
    "ArrangementClipsListWrapper", "TakeLanesListWrapper", "MpePitchBendUsesTuning",
    "ViewStateSessionTrackWidth", "BreakoutIsExpanded",
})
#: Elements added in 12.x that Live 11 does not know.
POST_11_TAGS = POST_12049_TAGS | frozenset({
    "IsTuned", "NoteProbabilityGroups", "ProbabilityGroupIdGenerator",
})
TEMPLATE_SCHEMA_VERSION = "12.0_12300"


def strip_unsupported_members(el: ET.Element, version: str | None,
                              schema_dir: str | None = None) -> int:
    """Remove children the target Live version's schema does not know.

    Track/device templates written by Live 12.3 must not be copied into a
    ``12.0_12049`` or ``11.0_*`` set: they carry ``ArrangementClipsListWrapper``,
    ``TakeLanesListWrapper`` and ``MpePitchBendUsesTuning`` (and, for 11.x,
    ``IsTuned``), none of which exist in those schemas.  Uses the installed
    schema as the authority when available and measured fallback lists when it
    is not.

    Returns the number of elements removed.
    """
    key = schema_version_key(version)
    template = schema_version_key(TEMPLATE_SCHEMA_VERSION)
    if key is None or template is None or key >= template:
        return 0
    tags = schema_tags(version, schema_dir)
    if tags is None:
        # no schema file: fall back to the member lists measured against the
        # shipped 12.0_12049 and 11.0_11300 schemas
        fallback = POST_11_TAGS if key[0] < 12 else POST_12049_TAGS
    else:
        fallback = frozenset()

    removed = 0
    for parent in list(el.iter()):
        for child in list(parent):
            if not isinstance(child.tag, str):
                continue
            unknown = (child.tag not in tags) if tags else (child.tag in fallback)
            if unknown:
                parent.remove(child)
                removed += 1
    return removed


def normalise_device_list_ids(el: ET.Element) -> None:
    """Give every ``Devices`` list 0..n-1 local ids.

    Preset racks carry ``Id="0"`` on every device of every chain, which Live
    refuses as "Non-unique list ids" once two devices share a list.  The top
    device's own id is assigned by the caller.
    """
    for holder in el.iter("Devices"):
        i = 0
        for child in holder:
            if not isinstance(child.tag, str) or child.get("Id") is None:
                continue
            child.set("Id", str(i))
            i += 1


def _schema_members(version: str | None,
                    schema_dir: str | None = None) -> dict[str, dict[str, str]] | None:
    """{class: {member: type}} from Live's shipped schema, or None."""
    directory = _schema_dir(schema_dir)
    if not version or not directory:
        return None
    return _schema_members_cached(version, os.path.join(directory, version + ".txt"))


@lru_cache(maxsize=4)
def _schema_members_cached(version: str,
                           path: str) -> dict[str, dict[str, str]] | None:
    if not os.path.exists(path):
        return None
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return None
    out: dict[str, dict[str, str]] = {}
    for cls in root:
        if not isinstance(cls.tag, str):
            continue
        out[cls.tag] = {m.tag: m.get("Type") for m in cls if isinstance(m.tag, str)}
    return out


def audit(root: ET.Element, schema: bool = True) -> list[Problem]:
    """Non-fatal problems: data Live will repair, clamp, drop or reorder.

    These do not stop a set opening, but each one means the saved file does not
    mean what its author wrote.  Run this in tests and before shipping.
    """
    out: list[Problem] = []
    paths = PathIndex(root)
    ls = root.find("LiveSet")
    if ls is None:
        _add(out, paths, "no_liveset", "root has no LiveSet", root)
        return out
    trs = ls.find("Tracks")
    tracks = list(trs) if trs is not None else []
    track_ids = {t.get("Id") for t in tracks}
    scenes = len(list(ls.find("Scenes"))) if ls.find("Scenes") is not None else 0

    # A MinorVersion newer than the installed schema is a "will not open"
    # condition the validator deliberately does not refuse (a saved copy still
    # round-trips byte for byte), but every save path warns on it.
    if not schema_openable(root.get("MinorVersion")):
        _add(out, paths, "schema_too_new",
             f"MinorVersion {root.get('MinorVersion')!r} is newer than the newest "
             f"installed schema {newest_schema_version()!r}", ls)

    # Group membership is stored twice; a mismatch silently reroutes audio.
    for t in tracks:
        if t.tag not in TRACK_TAGS:
            continue
        mismatch = group_routing_mismatch(t)
        if mismatch:
            _add(out, paths, "group_routing_mismatch",
                 f"track {t.get('Id')}: {mismatch}", t)
        if t.tag == "GroupTrack":
            gslots = t.find("Slots")
            n_gslots = len(list(gslots)) if gslots is not None else 0
            if n_gslots != scenes:
                _add(out, paths, "group_slot_count",
                     f"group {t.get('Id')}: {n_gslots} GroupTrackSlots vs "
                     f"{scenes} scenes", t)
            freeze = t.find("DeviceChain/FreezeSequencer/ClipSlotList")
            n_freeze = len(list(freeze)) if freeze is not None else 0
            if n_freeze not in (0, scenes):
                _add(out, paths, "group_freeze_slot_count",
                     f"group {t.get('Id')}: {n_freeze} freeze slots vs "
                     f"{scenes} scenes", t)

    # NextPointeeId: only its legality matters (validate); real Live sets keep
    # headroom after deleted objects, so a max+1 mismatch is not a defect.

    # compound elements with a duplicated child (schema-checked when available)
    members = _schema_members(root.get("MinorVersion")) if schema else None
    # Without Live's schema there is no authority for which members are lists
    # (-1) or arrays (-3).  Guessing produces false positives on legitimate
    # containers such as Breakpoints, so the check is skipped.
    if members is not None:
        for parent in root.iter():
            if parent.tag in LIST_CONTAINERS:
                continue
            counts: dict[str, int] = {}
            for child in parent:
                if isinstance(child.tag, str):
                    counts[child.tag] = counts.get(child.tag, 0) + 1
            for tag, n in counts.items():
                if n < 2:
                    continue
                if parent.tag in members:
                    mtype = members[parent.tag].get(tag)
                    if mtype in ("-1", "-3") or mtype is None:
                        continue
                else:
                    continue  # unknown container: not our call
                _add(out, paths, "duplicate_compound_child",
                     f"<{parent.tag}> has {n}x <{tag}>", parent)

    for t in tracks:
        # clips
        ev = t.find("DeviceChain/MainSequencer/ClipTimeable/ArrangerAutomation/Events")
        vtimes: list[float] = []
        if ev is not None:
            for c in ev:
                if c.tag not in ("MidiClip", "AudioClip"):
                    continue
                tt = _float(c.get("Time"), 0.0)
                vtimes.append(tt)
                cs = c.find("CurrentStart")
                if cs is not None and abs(_float(cs.get("Value"), 0.0) - tt) > 1e-9:
                    _add(out, paths, "clip_time_mismatch",
                         f"clip Id {c.get('Id')} Time={_num(tt)} but "
                         f"CurrentStart={cs.get('Value')}", c)
                ce = c.find("CurrentEnd")
                if ce is not None and _float(ce.get("Value"), 0.0) < tt - 1e-9:
                    _add(out, paths, "clip_end_before_start",
                         f"clip Id {c.get('Id')} CurrentEnd < Time", c)
            if vtimes != sorted(vtimes):
                _add(out, paths, "arrangement_unsorted",
                     f"track {t.get('Id')} Events not sorted by Time", t)
        # clip Ids are local display ids: Live reuses them across slots and
        # containers (a Factory "Sample Reference" set even uses 0 for all), so
        # uniqueness is not asserted here.  New clips still get the next free id.
        for slot in t.findall("DeviceChain/MainSequencer/ClipSlotList/ClipSlot"):
            for c in slot.findall("ClipSlot/Value/*"):
                if c.tag in ("MidiClip", "AudioClip"):
                    if c.get("Time") not in (None, "0"):
                        _add(out, paths, "session_clip_time",
                             f"session clip Id {c.get('Id')} Time != 0", c)

    # routing
    for el in root.iter("Target"):
        value = el.get("Value", "")
        m = re.match(r"Audio(?:Out|In)/Track\.(\d+)", value)
        if m and m.group(1) not in track_ids:
            _add(out, paths, "routing_orphan",
                 f"routing {value} names no track", el)

    # sends pre count
    n_ret = len([t for t in tracks if t.tag == "ReturnTrack"])
    pre = ls.find("SendsPre")
    if pre is not None and len(list(pre)) != n_ret:
        _add(out, paths, "sends_pre_count",
             f"SendsPre {len(list(pre))} vs {n_ret} returns", pre)

    # notes and per-note expression
    for clip in root.iter():
        if clip.tag not in ("MidiClip", "AudioClip"):
            continue
        durations: dict[int, float] = {}
        max_note_id = 0
        for note in clip.iter("MidiNoteEvent"):
            nid = _int(note.get("NoteId"), 0)
            durations[nid] = _float(note.get("Duration"), 0.0)
            max_note_id = max(max_note_id, nid)
            for attr, lo, hi in (("Velocity", 1.0, 127.0), ("OffVelocity", 0.0, 127.0),
                                 ("Probability", 0.0, 1.0)):
                if note.get(attr) is None:
                    continue
                v = _float(note.get(attr), 0.0)
                if not lo <= v <= hi:
                    _add(out, paths, "note_value_clamp",
                         f"NoteId {nid} {attr}={v} clamped", note)
            if _float(note.get("Duration"), 0.0) < 0:
                _add(out, paths, "negative_duration",
                     f"NoteId {nid} Duration < 0", note)
            for attr in ("Time", "Duration"):
                v = _float(note.get(attr), 0.0)
                if abs(v - snap_time(v)) > 1e-9:
                    _add(out, paths, "note_off_grid",
                         f"NoteId {nid} {attr}={v} not on 1/{int(GRID)} grid", note)
        gen = clip.find("Notes/NoteIdGenerator/NextId")
        if gen is not None and _int(gen.get("Value"), 0) <= max_note_id:
            _add(out, paths, "note_id_generator",
                 f"NextId {gen.get('Value')} <= max NoteId {max_note_id}", gen)
        for kt in clip.findall("Notes/KeyTracks/KeyTrack"):
            mk = kt.find("MidiKey")
            if mk is not None:
                kv = _int(mk.get("Value"), -1)
                if not 0 <= kv <= 127:
                    _add(out, paths, "midi_key_range",
                         f"MidiKey {kv} outside 0..127", mk)
        for lst in clip.iter("PerNoteEventList"):
            cc = _int(lst.get("CC"), 0)
            nid = _int(lst.get("NoteId"), 0)
            lo, hi = (-8192.0, 8191.0) if cc == -2 else (0.0, 127.0)
            dur = durations.get(nid)
            for e in lst.findall("Events/PerNoteEvent"):
                off = _float(e.get("TimeOffset"), 0.0)
                if dur is not None and (off < -1e-9 or off > dur + 1e-9):
                    _add(out, paths, "per_note_event_bounds",
                         f"NoteId {nid} CC {cc} offset {_num(off)} outside "
                         f"[0, {_num(dur)}]", e)
                val = _float(e.get("Value"), 0.0)
                if not lo <= val <= hi:
                    _add(out, paths, "per_note_value_clamp",
                         f"NoteId {nid} CC {cc} Value {val} clamped", e)

    # scenes themselves
    sc = ls.find("Scenes")
    if sc is not None and scenes:
        ids = [s.get("Id") for s in sc]
        if len(ids) != len(set(ids)):
            _add(out, paths, "duplicate_scene_id", "Scene Id repeated", sc)
    return out
