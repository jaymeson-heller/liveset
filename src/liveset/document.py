"""Core .als document model.

An .als file is a gzipped XML document.  This module reads and writes them and
provides the mutations a music-production agent or tool needs::

    doc = LiveSet.load("song.als")
    doc.set_tempo(134)
    doc.set_scale("E", "major")
    track = doc.add_midi_track("BASS", color=14, volume_db=-6)
    doc.add_clip(track, [midi_note("G#1", 0, 1, 100)], bars=8)
    doc.save("song2.als")

Everything is offline: a user's open Live session is never touched.
"""

from __future__ import annotations

import copy
import gzip
import os
import re
import wave
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from . import alslib as _validate
from . import templates

XML_DECL = '<?xml version="1.0" encoding="UTF-8"?>\n'
SCALES = {
    "major": 0, "minor": 1, "dorian": 2, "phrygian": 3, "lydian": 4,
    "mixolydian": 5, "locrian": 6, "harmonic minor": 7, "melodic minor": 8,
    "whole tone": 9, "half tone": 10, "major pentatonic": 11,
    "minor pentatonic": 12, "minor blues": 13, "major blues": 14,
    "diminished": 15, "combined": 16,
}
PITCH_CLASSES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
NOTE_NAMES = PITCH_CLASSES
NOTE_OFFSETS = {n: i for i, n in enumerate(PITCH_CLASSES)}
_SCALE_NAMES = {v: k.title() for k, v in SCALES.items()}


# --------------------------------------------------------------------------
# low level
# --------------------------------------------------------------------------

def _gzip_read(path: str) -> bytes:
    with gzip.open(path, "rb") as f:
        return f.read()


def _num(x) -> str:
    """Shortest round-trip text, matching Live's own number formatting."""
    return _validate._num(x)


def extract_element(xml_text: str, tag: str) -> str:
    """Return the first complete <tag>...</tag> block from a text document."""
    start = xml_text.find("<" + tag)
    if start < 0:
        raise ValueError(f"no <{tag}> in document")
    first_end = xml_text.find(">", start)
    if first_end > start and xml_text[first_end - 1] == "/":
        return xml_text[start:first_end + 1]
    depth = 0
    for m in re.finditer(r"<(/?)" + re.escape(tag) + r"(\s|>)", xml_text):
        if m.start() < start:
            continue
        if m.group(1) == "":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return xml_text[start:m.end()]
    raise ValueError(f"unclosed <{tag}>")


def load_adv_device(path: str, tag: str | None = None) -> ET.Element:
    """Load a Live .adv/.adg preset and return its set-level device element.

    Presets are gzipped XML with an <Ableton> root.  ``.adv`` files hold a bare
    device.  ``.adg`` rack files hold::

        <GroupDevicePreset><Device>...</Device><BranchPresets>...</BranchPresets>

    and the ``Device`` element's own ``Branches`` list is empty; the rack
    content lives in ``BranchPresets``.  The preset is therefore unwrapped and
    its branch presets are converted into real ``Branches`` entries.  If a
    preset shape cannot be converted a clear error is raised rather than
    writing an invalid document.
    """
    text = _gzip_read(path).decode("utf-8", errors="ignore")
    root = ET.fromstring(text)
    gdp = None
    if root.tag == "GroupDevicePreset":
        gdp = root
    elif root.tag == "Ableton" and len(list(root)) == 1 \
            and list(root)[0].tag == "GroupDevicePreset":
        gdp = list(root)[0]
    if gdp is not None and (tag is None or tag == "GroupDevicePreset"
                            or _group_preset_has_device(gdp, tag)):
        return _rack_from_group_preset(gdp, path)
    dev = _pick_preset_device(root, tag, path)
    if dev.tag == "GroupDevicePreset":
        dev = _rack_from_group_preset(dev, path)
    elif dev.tag.endswith("BranchPreset") or dev.tag == "AbletonDevicePreset":
        raise ValueError(
            f"{path}: root <{dev.tag}> is a rack branch, not a device; load the "
            ".adg with load_adv_device() or build it with a rack builder"
        )
    return dev


def _group_preset_has_device(gdp: ET.Element, tag: str) -> bool:
    holder = gdp.find("Device")
    return holder is not None and any(d.tag == tag for d in holder)


def _pick_preset_device(root: ET.Element, tag: str | None, path: str) -> ET.Element:
    candidates = list(root) if root.tag == "Ableton" else [root]
    if not candidates:
        raise ValueError("empty preset: " + path)
    if tag is None:
        return candidates[0]
    for el in candidates:
        if el.tag == tag:
            return el
        if el.tag == "GroupDevicePreset":
            inner = el.find("Device")
            if inner is not None:
                for dev in inner:
                    if dev.tag == tag:
                        return dev
    raise ValueError(f"no <{tag}> in {path}")


#: BranchPreset tag -> (set-level branch tag, DeviceChain child tag).
BRANCH_PRESET_MAP = {
    "InstrumentBranchPreset": ("InstrumentBranch", "MidiToAudioDeviceChain"),
    "DrumBranchPreset": ("DrumBranch", "MidiToAudioDeviceChain"),
    "AudioEffectBranchPreset": ("AudioEffectBranch", "AudioToAudioDeviceChain"),
    "MidiEffectBranchPreset": ("MidiEffectBranch", "MidiToMidiDeviceChain"),
}


def _rack_from_group_preset(gdp: ET.Element, path: str) -> ET.Element:
    """``GroupDevicePreset`` -> its set-level rack device with real Branches."""
    holder = gdp.find("Device")
    dev = next((c for c in holder), None) if holder is not None else None
    if dev is None:
        raise ValueError(
            f"{path}: GroupDevicePreset has no <Device>; build the rack with a "
            "rack builder"
        )
    dev = copy.deepcopy(dev)

    branches = gdp.find("BranchPresets")
    if branches is not None and len(list(branches)):
        target = dev.find("Branches")
        if target is None:
            raise ValueError(
                f"{path}: <{dev.tag}> has no <Branches>; cannot convert BranchPresets"
            )
        if not len(list(target)):
            for i, bp in enumerate(branches):
                branch = _branch_from_preset(bp, path)
                branch.set("Id", str(i))
                target.append(branch)

    returns = gdp.find("ReturnBranchPresets")
    if returns is not None and len(list(returns)):
        target = dev.find("ReturnBranches")
        if target is None:
            raise ValueError(
                f"{path}: <{dev.tag}> has no <ReturnBranches>; cannot convert "
                "ReturnBranchPresets"
            )
        if not len(list(target)):
            for i, bp in enumerate(returns):
                branch = _branch_from_preset(bp, path, target_tag="ReturnBranch")
                branch.set("Id", str(i))
                target.append(branch)

    normalise_preset_device_ids(dev)
    return dev


def _branch_from_preset(bp: ET.Element, path: str,
                        target_tag: str | None = None) -> ET.Element:
    """Convert one ``*BranchPreset`` into the set-level branch element."""
    mapped = BRANCH_PRESET_MAP.get(bp.tag)
    if mapped is None:
        raise ValueError(
            f"{path}: unsupported rack branch <{bp.tag}>; build the rack with a "
            "rack builder"
        )
    branch_tag, chain_tag = mapped
    branch = ET.Element(target_tag or branch_tag)
    ET.SubElement(branch, "LomId").set("Value", "0")

    src_name = bp.find("Name")
    name = ET.SubElement(branch, "Name")
    if src_name is not None and len(list(src_name)):
        name.extend(copy.deepcopy(list(src_name)))
    else:
        ET.SubElement(name, "EffectiveName").set(
            "Value", (src_name.get("Value", "") if src_name is not None else ""))
        ET.SubElement(name, "UserName").set("Value", "")
        ET.SubElement(name, "Annotation").set("Value", "")
        ET.SubElement(name, "MemorizedFirstClipName").set("Value", "")

    ET.SubElement(branch, "IsSelected").set("Value", "false")

    chain = ET.SubElement(ET.SubElement(branch, "DeviceChain"), chain_tag)
    chain.set("Id", "0")   # DeviceChain is a slot list; Live needs the member Id
    devices = ET.SubElement(chain, "Devices")
    for preset in bp.findall("DevicePresets/AbletonDevicePreset"):
        dev = preset.find("Device")
        if dev is None or not len(list(dev)):
            continue
        devices.append(copy.deepcopy(dev[0]))
    ET.SubElement(chain, "SignalModulations")

    src_range = bp.find("BranchSelectorRange")
    if src_range is not None:
        branch.append(copy.deepcopy(src_range))
    else:
        rng = ET.SubElement(branch, "BranchSelectorRange")
        for tag in ("Min", "Max", "CrossfadeMin", "CrossfadeMax"):
            ET.SubElement(rng, tag).set("Value", "0")

    solo = bp.find("IsSoloed")
    ET.SubElement(branch, "IsSoloed").set(
        "Value", solo.get("Value", "false") if solo is not None else "false")
    width = bp.find("SessionViewBranchWidth")
    ET.SubElement(branch, "SessionViewBranchWidth").set(
        "Value", width.get("Value", "8") if width is not None else "8")
    ET.SubElement(branch, "IsHighlightedInSessionView").set("Value", "false")
    src_ctx = bp.find("SourceContext")
    if src_ctx is not None:
        branch.append(copy.deepcopy(src_ctx))
    else:
        ET.SubElement(ET.SubElement(branch, "SourceContext"), "Value")
    ET.SubElement(branch, "Color").set("Value", "0")
    for tag in ("AutoColored", "AutoColorScheme"):
        src = bp.find(tag)
        if src is not None:
            branch.append(copy.deepcopy(src))
    ET.SubElement(branch, "SoloActivatedInSessionMixer").set("Value", "false")
    ET.SubElement(branch, "DevicesListWrapper", {"LomId": "0"})

    mixer_dev = bp.find("MixerPreset/AbletonDevicePreset/Device")
    if mixer_dev is None or not len(list(mixer_dev)):
        raise ValueError(
            f"{path}: <{bp.tag}> has no MixerPreset/Device; build the rack with a "
            "rack builder"
        )
    mixer = copy.deepcopy(mixer_dev[0])
    mixer.tag = "MixerDevice"
    branch.append(mixer)

    if branch_tag == "DrumBranch":
        zone = bp.find("ZoneSettings")
        info = ET.SubElement(branch, "BranchInfo")
        # Live maps a pad to a clip note as clip_note = 128 - ReceivingNote,
        # so 92 is the default for a pad that must fire on note 36.
        for tag, default in (("ReceivingNote", 92), ("SendingNote", 60), ("ChokeGroup", 0)):
            src = zone.find(tag) if zone is not None else None
            ET.SubElement(info, tag).set(
                "Value", src.get("Value", str(default)) if src is not None else str(default))
    elif bp.find("ZoneSettings") is not None:
        branch.append(copy.deepcopy(bp.find("ZoneSettings")))
    return branch


def normalise_preset_device_ids(el: ET.Element) -> None:
    """Every nested ``Devices`` list gets 0..n-1 local ids (presets use all 0)."""
    _validate.normalise_device_list_ids(el)


def midi_note(pitch: int | str, start: float, duration: float = 0.5,
              velocity: int = 100) -> dict:
    """Helper: pitch can be a MIDI number or a name like 'G#1' / 'F#2'."""
    if isinstance(pitch, str):
        pitch = note_to_midi(pitch)
    return {"pitch": int(pitch), "start": float(start),
            "duration": float(duration), "velocity": int(velocity)}


def note_to_midi(name: str) -> int:
    m = re.match(r"^([A-Ga-g])([#b]?)(-?\d+)$", name.strip())
    if not m:
        raise ValueError("bad note name: " + name)
    pc = NOTE_OFFSETS[m.group(1).upper()]
    if m.group(2) == "#":
        pc += 1
    elif m.group(2) == "b":
        pc -= 1
    return (int(m.group(3)) + 2) * 12 + pc  # C3 = 60 (Ableton convention)


def midi_to_note(value: int) -> str:
    return f"{PITCH_CLASSES[value % 12]}{value // 12 - 2}"


# --------------------------------------------------------------------------
# IDs
# --------------------------------------------------------------------------

class IdPool:
    """Allocates document-unique Id values and can renumber subtrees.

    Live has three id namespaces: document-global target ids, per-list item
    ids, and per-track device ids.  Only the first is governed by
    NextPointeeId.  This pool therefore:

    * starts at ``max(NextPointeeId, highest existing global id)``, never at an
      arbitrary large round number;
    * hands out ids above every id already present in the document, so a new
      target can never collide with a local id either;
    * when renumbering a subtree, only touches global-id elements and only
      remaps references for old ids that occur exactly once in that subtree.
    """

    def __init__(self, root: ET.Element):
        self.root = root
        # every Id in the document, so a fresh global id cannot collide with a
        # local one either (Live keeps them apart, but a shared value confuses
        # naive tooling and us)
        used = set()
        for el in root.iter():
            v = el.get("Id")
            if v is not None and v.lstrip("-").isdigit():
                used.add(int(v))
        self.used = used
        # the global high-water mark is a *global-id* quantity only: device and
        # plugin list ids can be far larger than any target id and must not drag
        # NextPointeeId up with them
        gmax = max(_validate.global_ids(root), default=0)
        nxt = _validate._next_pointee_element(root)
        declared = _validate._int(nxt.get("Value"), 0) if nxt is not None else 0
        # next_id is "the last id handed out"; declared is "the next free id"
        self.next_id = max(declared - 1, gmax)

    def allocate(self) -> int:
        self.next_id += 1
        while self.next_id in self.used:
            self.next_id += 1
        self.used.add(self.next_id)
        self._bump()
        return self.next_id

    def _bump(self) -> None:
        """Keep NextPointeeId ahead of every allocated id, as Live does."""
        nxt = _validate._next_pointee_element(self.root)
        if nxt is not None and self.next_id >= _validate._int(nxt.get("Value"), 0):
            nxt.set("Value", str(self.next_id + 1))

    def renumber(self, el: ET.Element, threshold: int = 0,
                 global_only: bool = True) -> dict[int, int]:
        """Give every global Id in this subtree a fresh unique value.

        References (``Pointee/@Id``, ``PointeeId/@Value``) inside the subtree
        are updated only for old ids that are unique there; a duplicated old id
        is ambiguous and remapping it would repoint an envelope at the wrong
        target.  With ``global_only=False`` every ``Id`` attribute at or above
        ``threshold`` is renumbered as well, which is only correct for a subtree
        whose local ids are being copied verbatim (a whole track).

        Returns the old->new map (unique old ids only).
        """
        mapping: dict[int, int] = {}
        if el.get("Id") is None and global_only and _validate.is_global_id_tag(el.tag):
            el.set("Id", str(self.allocate()))

        occurrences: dict[int, int] = {}
        for node in el.iter():
            v = node.get("Id")
            if v is None or not v.lstrip("-").isdigit():
                continue
            old = int(v)
            if old < threshold:
                continue
            if global_only and not _validate.is_global_id_tag(node.tag):
                continue
            occurrences[old] = occurrences.get(old, 0) + 1

        for node in el.iter():
            v = node.get("Id")
            if v is None or not v.lstrip("-").isdigit():
                continue
            old = int(v)
            if old < threshold:
                continue
            if global_only and not _validate.is_global_id_tag(node.tag):
                continue
            new = self.allocate()
            node.set("Id", str(new))
            if occurrences.get(old) == 1 and old != 0:
                mapping[old] = new

        if mapping:
            refs = {str(k) for k in mapping}
            for node in el.iter():
                if node.tag == "Pointee" and node.get("Id") in refs:
                    node.set("Id", str(mapping[int(node.get("Id"))]))
                elif node.tag == "PointeeId" and node.get("Value") in refs:
                    node.set("Value", str(mapping[int(node.get("Value"))]))
        return mapping


# --------------------------------------------------------------------------
# document
# --------------------------------------------------------------------------

@dataclass
class TrackInfo:
    name: str
    element: ET.Element
    kind: str


class LiveSet:
    def __init__(self, tree: ET.Element):
        self.tree = tree                      # <Ableton>
        root = tree.find("LiveSet")
        if root is None:
            raise ValueError("not a Live set")
        self.root = root                      # <LiveSet>
        self.ids = IdPool(root)

    # -- io ---------------------------------------------------------------
    @classmethod
    def load(cls, path: str) -> LiveSet:
        """Load a gzipped or plain-XML .als (alslib.load auto-detects)."""
        return cls(ET.fromstring(_validate.load(path)))

    @classmethod
    def new(cls, base: str | None = None) -> LiveSet:
        """Create a set: from ``base`` when given, else a minimal empty one.

        Without ``base`` the result holds one empty MIDI track and one scene.
        It deliberately contains no devices, samples or preset state; pass the
        path of your own empty-set template for production work.
        """
        if base is not None:
            return cls.load(base)
        return cls(templates.empty_set())

    def save(self, path: str, validate: bool = True, *,
             allow_newer_schema: bool = False) -> None:
        """Write the set.  Refuses a schema the installed Live cannot open.

        When ``ABLETON_SCHEMA_DIR`` is configured, a document declaring a
        MinorVersion newer than the newest schema shipped with the installed
        Live is refused because Live cannot open it.  Without the schema
        directory there is nothing to compare against, so the gate is inactive.
        """
        if not allow_newer_schema:
            problem = self.schema_problem()
            if problem:
                raise ValueError(problem)
        self._refresh_next_pointee()
        if validate:
            problems = self.validate()
            if problems:
                raise ValueError("invalid set: " + "; ".join(str(p) for p in problems[:8]))
        body = XML_DECL + ET.tostring(self.tree, encoding="unicode") + "\n"
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        _validate.save(body, path)

    def validate(self):
        """Run Live's structural invariants (ids, slots, MPE, envelopes)."""
        return _validate.validate(self.tree)

    def audit(self):
        """Non-fatal issues: values Live would quietly repair or drop."""
        return _validate.audit(self.tree)

    def minor_version(self) -> str | None:
        return self.tree.get("MinorVersion")

    def schema_problem(self) -> str | None:
        """A message when this set's schema is newer than the installed Live."""
        version = self.minor_version()
        if _validate.schema_openable(version):
            return None
        newest = _validate.newest_schema_version() or "unknown"
        return (f"refusing to save: MinorVersion {version!r} is newer than the "
                f"newest schema shipped with this Live ({newest}); the installed "
                "Live cannot open the result. Pass allow_newer_schema=True to "
                "write it anyway.")

    def master_track(self) -> ET.Element:
        """``MainTrack`` (12.x) or ``MasterTrack`` (Live 11)."""
        el = _validate.master_track(self.root)
        if el is None:
            raise ValueError("no master track (MainTrack/MasterTrack)")
        return el

    def master_tag(self) -> str:
        return self.master_track().tag

    def _refresh_next_pointee(self) -> None:
        """Write NextPointeeId = highest global id + 1, preserving headroom.

        The value already in the document is authoritative when it is higher
        than everything allocated so far: Live keeps headroom after deleted
        objects and rewriting it to max + 1 would churn the file.
        """
        el = self.root.find("NextPointeeId")
        if el is None:
            return
        declared = _validate._int(el.get("Value"), 0)
        nxt = max(self.ids.next_id, declared - 1, _validate.max_global_id(self.tree)) + 1
        el.set("Value", str(nxt))

    def _scene_count(self) -> int:
        scenes = self.root.find("Scenes")
        return len(list(scenes)) if scenes is not None else 0

    # -- global -----------------------------------------------------------
    def set_tempo(self, bpm: float) -> None:
        """Set the song tempo, preserving the shape of tempo automation.

        Tempo automation lives on the master track and overrides ``Manual``, so
        writing only ``Manual`` silently does nothing on a song with a tempo
        envelope.  Scaling every event by ``new/old`` keeps the arrangement's
        relative tempo curve instead of flattening it.
        """
        mixer = self.master_track().find("DeviceChain/Mixer")
        tempo = mixer.find("Tempo") if mixer is not None else None
        if tempo is None:
            raise ValueError("no master tempo")
        manual = tempo.find("Manual")
        if manual is None:
            raise ValueError("no master tempo Manual")
        old = _validate._float(manual.get("Value"), bpm)
        manual.set("Value", _num(float(bpm)))
        if old <= 0:
            return
        ratio = float(bpm) / old
        target = tempo.find("AutomationTarget")
        if target is None:
            return
        tid = target.get("Id")
        for env in self.root.iter("AutomationEnvelope"):
            p = env.find("EnvelopeTarget/PointeeId")
            if p is None or p.get("Value") != tid:
                continue
            for ev in env.iter("FloatEvent"):
                ev.set("Value", _num(_validate.snap_time(
                    _validate._float(ev.get("Value"), bpm) * ratio)))

    def set_scale(self, root: str, name: str = "major") -> None:
        """Set the song scale in whichever dialect this document uses.

        Live 12.0 writes ``ScaleInformation/RootNote`` plus a scale *name*
        ("Major"); 12.3+ writes ``Root`` plus the integer enum.  Writing the
        wrong pair either crashes (missing element) or changes the scale
        silently.
        """
        el = self.root.find("ScaleInformation")  # direct child of LiveSet
        if el is None:
            raise ValueError("no song scale")
        root_el = el.find("Root")
        old_style = root_el is None
        if root_el is None:
            root_el = el.find("RootNote")
        if root_el is None:
            raise ValueError("ScaleInformation has neither Root nor RootNote")
        root_val = (root.upper() if isinstance(root, str) else root)
        if isinstance(root_val, str) and root_val in NOTE_OFFSETS:
            root_val = NOTE_OFFSETS[root_val]
        root_el.set("Value", str(int(root_val)))
        name_el = el.find("Name")
        if name_el is None:
            raise ValueError("ScaleInformation has no Name")
        if isinstance(name, str) and name.strip().lstrip("-").isdigit():
            name_val = int(name)
            name_text = _SCALE_NAMES.get(name_val, "Major")
        else:
            name_text = str(name).title()
            name_val = SCALES[str(name).lower()]
        if old_style:
            name_el.set("Value", name_text)
        else:
            name_el.set("Value", str(name_val))

    def arrange_loop(self, start_bar: float, end_bar: float, on: bool = True) -> None:
        """Set the arrangement loop in bars (bar 1 = beat 0).

        Live stores the loop on ``LiveSet/Transport`` in beats: ``LoopOn``,
        ``LoopStart``, ``LoopLength``.
        """
        if end_bar <= start_bar:
            raise ValueError("end_bar must be after start_bar")
        transport = self.root.find("Transport")
        if transport is None:
            transport = ET.SubElement(self.root, "Transport")
        self._set_value(transport, "LoopStart", _num((start_bar - 1.0) * 4.0))
        self._set_value(transport, "LoopLength", _num((end_bar - start_bar) * 4.0))
        self._set_value(transport, "LoopOn", "true" if on else "false")

    def arrangement_loop(self) -> dict:
        """Current arrangement loop in 1-based bars (``on``, ``start_bar``, ``end_bar``)."""
        transport = self.root.find("Transport")
        if transport is None:
            return {"on": False, "start_bar": 1.0, "end_bar": 1.0}
        start_el = transport.find("LoopStart")
        length_el = transport.find("LoopLength")
        start = _validate._float(start_el.get("Value"), 0.0) if start_el is not None else 0.0
        length = _validate._float(length_el.get("Value"), 0.0) if length_el is not None else 0.0
        on_el = transport.find("LoopOn")
        return {
            "on": on_el is not None and on_el.get("Value") == "true",
            "start_bar": start / 4.0 + 1.0,
            "end_bar": (start + length) / 4.0 + 1.0,
        }

    # -- tracks -----------------------------------------------------------
    def tracks(self) -> list[TrackInfo]:
        out = []
        container = self.root.find("Tracks")
        if container is None:
            return out
        for el in container:
            if el.tag not in ("MidiTrack", "AudioTrack", "GroupTrack"):
                continue
            name_el = el.find("Name/EffectiveName")
            out.append(TrackInfo(name_el.get("Value") if name_el is not None else "",
                                 element=el, kind=el.tag))
        return out

    def track(self, name: str) -> TrackInfo:
        for t in self.tracks():
            if t.name == name:
                return t
        raise KeyError(name)

    def _new_track_element(self, kind: str, template: str | None) -> ET.Element:
        if template is not None:
            with open(template, encoding="utf-8") as fh:
                el = ET.fromstring(fh.read())
        elif kind == "MidiTrack":
            el = templates.midi_track(scenes=self._scene_count())
        elif kind == "AudioTrack":
            el = templates.audio_track(scenes=self._scene_count())
        elif kind == "GroupTrack":
            el = templates.group_track(scenes=self._scene_count() or 1)
        else:
            el = templates.return_track()
        # A template written by a newer Live must not inject members the
        # target schema does not know.
        _validate.strip_unsupported_members(el, self.minor_version())
        return el

    def add_midi_track(self, name: str, color: int = 8, volume_db: float = 0.0,
                       sends: Sequence[float] = (), template: str | None = None,
                       group: TrackInfo | None = None) -> TrackInfo:
        """Add a MIDI track, optionally routed into ``group``.

        ``group``, if given, is the ``TrackInfo`` returned by
        ``add_group_track``; the track is routed into it and inserted
        immediately after it (and any of its existing children), the adjacency
        Live requires.
        """
        el = self._new_track_element("MidiTrack", template)
        el.set("Id", str(self.ids.allocate()))
        self._set_name(el, name)
        self._set_color(el, color)
        self._set_volume(el, volume_db)
        self._set_sends(el, sends)
        self._set_text(el, "TrackGroupId", str(group.element.get("Id")) if group else "-1")
        self._set_text(el, "LinkedTrackGroupId", "-1")
        if group is not None:
            self._route_to_group(el)
        else:
            self._route_main(el)
        # fresh device + clip areas
        devices = el.find("DeviceChain/DeviceChain/Devices")
        if devices is not None:
            for child in list(devices):
                devices.remove(child)
        events = el.find("DeviceChain/MainSequencer/ClipTimeable/ArrangerAutomation/Events")
        if events is not None:
            for child in list(events):
                events.remove(child)
        envelopes = el.find("AutomationEnvelopes/Envelopes")
        if envelopes is not None:
            for child in list(envelopes):
                envelopes.remove(child)
        self._sync_slots(el)
        self._sync_sends(el, sends)
        self.ids.renumber(el, threshold=0)
        container = self.root.find("Tracks")
        if container is None:
            raise ValueError("no Tracks element")
        if group is not None:
            gid = group.element.get("Id")
            pos = list(container).index(group.element) + 1
            while pos < len(container) and container[pos].find("TrackGroupId").get("Value") == gid:
                pos += 1
            container.insert(pos, el)
        else:
            # keep returns at the end
            pos = len(container)
            for i, child in enumerate(list(container)):
                if child.tag in ("ReturnTrack", "MasterTrack"):
                    pos = i
                    break
            container.insert(pos, el)
        return TrackInfo(name=name, element=el, kind="MidiTrack")

    def _route_to_group(self, track: ET.Element) -> None:
        """Route a track's audio output into its enclosing group track.

        Live infers the enclosing group from ``TrackGroupId`` plus document
        order (the group's ``GroupTrack`` element immediately precedes its
        children).  A child routed into a group has
        ``Target Value="AudioOut/GroupTrack"`` with no id in it.
        """
        routing = track.find("DeviceChain/AudioOutputRouting")
        if routing is None:
            return
        for child in list(routing):
            routing.remove(child)
        ET.SubElement(routing, "Target", {"Value": "AudioOut/GroupTrack"})
        ET.SubElement(routing, "UpperDisplayString", {"Value": "Group"})
        ET.SubElement(routing, "LowerDisplayString", {"Value": ""})
        mpe = ET.SubElement(routing, "MpeSettings")
        ET.SubElement(mpe, "ZoneType", {"Value": "0"})
        ET.SubElement(mpe, "FirstNoteChannel", {"Value": "1"})
        ET.SubElement(mpe, "LastNoteChannel", {"Value": "15"})

    def add_audio_track(self, name: str, color: int = 8, volume_db: float = 0.0,
                        sends: Sequence[float] = (), group: TrackInfo | None = None,
                        template: str | None = None) -> TrackInfo:
        """Like ``add_midi_track``, for a track that plays ``AudioClip``s."""
        el = self._new_track_element("AudioTrack", template)
        el.set("Id", str(self.ids.allocate()))
        self._set_name(el, name)
        self._set_color(el, color)
        self._set_volume(el, volume_db)
        self._set_sends(el, sends)
        self._set_text(el, "TrackGroupId", str(group.element.get("Id")) if group else "-1")
        self._set_text(el, "LinkedTrackGroupId", "-1")
        if group is not None:
            self._route_to_group(el)
        else:
            self._route_main(el)
        devices = el.find("DeviceChain/DeviceChain/Devices")
        if devices is not None:
            for child in list(devices):
                devices.remove(child)
        events = el.find("DeviceChain/MainSequencer/Sample/ArrangerAutomation/Events")
        if events is not None:
            for child in list(events):
                events.remove(child)
        envelopes = el.find("AutomationEnvelopes/Envelopes")
        if envelopes is not None:
            for child in list(envelopes):
                envelopes.remove(child)
        self._sync_slots(el)
        self._sync_sends(el, sends)
        # a generated or copied track may carry low-numbered ids; renumber
        # everything so no duplicate survives
        self.ids.renumber(el, threshold=0)
        container = self.root.find("Tracks")
        if container is None:
            raise ValueError("no Tracks element")
        if group is not None:
            # insert right after the group's last existing child (or the
            # group itself if it has none yet), keeping the group and all
            # its children contiguous.
            gid = group.element.get("Id")
            pos = list(container).index(group.element) + 1
            while pos < len(container) and container[pos].find("TrackGroupId").get("Value") == gid:
                pos += 1
            container.insert(pos, el)
        else:
            pos = len(container)
            for i, child in enumerate(list(container)):
                if child.tag in ("ReturnTrack", "MasterTrack"):
                    pos = i
                    break
            container.insert(pos, el)
        return TrackInfo(name=name, element=el, kind="AudioTrack")

    def add_group_track(self, name: str, color: int = 8, volume_db: float = 0.0,
                        sends: Sequence[float] = (),
                        template: str | None = None) -> TrackInfo:
        """A ``GroupTrack`` (a mixer bus with no clips of its own).

        Children are added afterwards with ``add_midi_track`` or
        ``add_audio_track`` and the ``group=`` argument.
        """
        el = self._new_track_element("GroupTrack", template)
        el.set("Id", str(self.ids.allocate()))
        self._set_name(el, name)
        self._set_color(el, color)
        self._set_volume(el, volume_db)
        self._set_sends(el, sends)
        self._set_text(el, "TrackGroupId", "-1")
        self._set_text(el, "LinkedTrackGroupId", "-1")
        self._route_main(el)
        devices = el.find("DeviceChain/DeviceChain/Devices")
        if devices is not None:
            for child in list(devices):
                devices.remove(child)
        envelopes = el.find("AutomationEnvelopes/Envelopes")
        if envelopes is not None:
            for child in list(envelopes):
                envelopes.remove(child)
        # Slots holds one GroupTrackSlot per scene -- same invariant as the
        # clip-slot lists on ordinary tracks, just a different container.
        scenes = self.root.find("Scenes")
        n_scenes = len(list(scenes)) if scenes is not None else 1
        slots = el.find("Slots")
        if slots is not None:
            existing = list(slots)
            proto = existing[0] if existing else None
            while proto is not None and len(list(slots)) < n_scenes:
                new = copy.deepcopy(proto)
                new.set("Id", str(len(list(slots))))
                slots.append(new)
            while len(list(slots)) > n_scenes:
                slots.remove(list(slots)[-1])
        self._sync_sends(el, sends)
        self.ids.renumber(el, threshold=0)
        container = self.root.find("Tracks")
        if container is None:
            raise ValueError("no Tracks element")
        pos = len(container)
        for i, child in enumerate(list(container)):
            if child.tag in ("ReturnTrack", "MasterTrack"):
                pos = i
                break
        container.insert(pos, el)
        return TrackInfo(name=name, element=el, kind="GroupTrack")

    def add_return_track(self, name: str, color: int = 8,
                         template: str | None = None) -> TrackInfo:
        """A ``ReturnTrack``, always inserted at the end of ``Tracks``.

        Adding a return changes every other track's required send count; call
        this *before* adding the tracks that will send to it, so their own
        ``_sync_sends`` picks up the right count the first time.
        """
        el = self._new_track_element("ReturnTrack", template)
        el.set("Id", str(self.ids.allocate()))
        self._set_name(el, name)
        self._set_color(el, color)
        self._set_text(el, "TrackGroupId", "-1")
        self._set_text(el, "LinkedTrackGroupId", "-1")
        devices = el.find("DeviceChain/DeviceChain/Devices")
        if devices is not None:
            for child in list(devices):
                devices.remove(child)
        envelopes = el.find("AutomationEnvelopes/Envelopes")
        if envelopes is not None:
            for child in list(envelopes):
                envelopes.remove(child)
        self.ids.renumber(el, threshold=0)
        container = self.root.find("Tracks")
        if container is None:
            raise ValueError("no Tracks element")
        pos = len(container)
        for i, child in enumerate(list(container)):
            if child.tag == "MasterTrack":
                pos = i
                break
        container.insert(pos, el)
        # Every return track carries a *full* Sends list sized to the total
        # return count, same as every other track type.  Resync all of them
        # whenever a new return appears, then renumber the copies the growth
        # path made (they duplicate global target ids).
        for existing in container:
            if existing.tag not in ("MidiTrack", "AudioTrack", "GroupTrack", "ReturnTrack"):
                continue
            if self._sync_sends(existing):
                self.ids.renumber(existing, threshold=0)
        self._sync_sends_pre()
        return TrackInfo(name=name, element=el, kind="ReturnTrack")

    def _sync_sends_pre(self) -> None:
        """``LiveSet/SendsPre`` is a document-global list, one ``SendPreBool``
        per return track.  A shorter list than the return count crashes Live on
        load; a longer one is tolerated.
        """
        sends_pre = self.root.find("SendsPre")
        if sends_pre is None:
            return
        container = self.root.find("Tracks")
        n_returns = len([t for t in container if t.tag == "ReturnTrack"])
        entries = list(sends_pre)
        while len(entries) < n_returns:
            new = ET.SubElement(sends_pre, "SendPreBool",
                                {"Id": str(len(entries)), "Value": "false"})
            entries.append(new)
        while len(entries) > n_returns:
            sends_pre.remove(entries.pop())

    def master_track_info(self) -> TrackInfo:
        """Wrap the master track as a ``TrackInfo`` so device helpers can
        target it directly."""
        return TrackInfo(name="Master", element=self.master_track(), kind=self.master_tag())

    def clone_track(self, name: str, new_name: str) -> TrackInfo:
        src = self.track(name).element
        if src.tag == "GroupTrack":
            raise ValueError(
                "cloning a group track would produce an empty group, which Live "
                "refuses; clone its member tracks instead")
        el = copy.deepcopy(src)
        _validate.strip_unsupported_members(el, self.minor_version())
        el.set("Id", str(self.ids.allocate()))
        self._set_name(el, new_name)
        self._sync_slots(el)
        self._sync_sends(el)
        self.ids.renumber(el, threshold=0)
        container = self.root.find("Tracks")
        pos = list(container).index(src) + 1
        container.insert(pos, el)
        return TrackInfo(name=new_name, element=el, kind=el.tag)

    def import_track(self, path: str, name: str, new_name: str | None = None) -> TrackInfo:
        """Copy a track (with its devices and samples) from another .als."""
        src = LiveSet.load(path).track(name).element
        if src.tag == "GroupTrack":
            raise ValueError(
                "importing a group track would produce an empty group, which Live "
                "refuses; import its member tracks instead")
        el = copy.deepcopy(src)
        _validate.strip_unsupported_members(el, self.minor_version())
        el.set("Id", str(self.ids.allocate()))
        new_name = new_name or name
        self._set_name(el, new_name)
        self._set_text(el, "TrackGroupId", "-1")
        self._set_text(el, "LinkedTrackGroupId", "-1")
        self._route_main(el)
        self._sync_slots(el)
        self._sync_sends(el)
        self.ids.renumber(el, threshold=0)
        container = self.root.find("Tracks")
        pos = len(container)
        for i, child in enumerate(list(container)):
            if child.tag in ("ReturnTrack", "MasterTrack"):
                pos = i
                break
        container.insert(pos, el)
        return TrackInfo(name=new_name, element=el, kind=el.tag)

    def remove_track(self, name: str) -> None:
        """Remove a track and repair every reference that pointed at it.

        Live tolerates dangling references but they silently reroute audio, so
        the group id, the routing targets and the group's slot list are fixed
        here rather than left for Live to guess.
        """
        el = self.track(name).element
        tid = el.get("Id")
        container = self.root.find("Tracks")
        if container is None:
            raise ValueError("no Tracks element")
        container.remove(el)
        if tid is None:
            return
        for t in container:
            g = t.find("TrackGroupId")
            if g is not None and g.get("Value") == tid:
                _validate.set_group_routing(t, None)
            slots = t.find("Slots")
            if slots is not None:
                for slot in list(slots):
                    if slot.tag == "GroupTrackSlot" and slot.get("Id") == tid:
                        slots.remove(slot)
        # a group left with no members is "Empty track group" on load; remove
        # it and re-parent its children (Live refuses the file otherwise)
        for g in [x for x in container if x.tag == "GroupTrack"]:
            gid = g.get("Id")
            if gid is None or any(
                (t.find("TrackGroupId") is not None
                 and t.find("TrackGroupId").get("Value") == gid)
                for t in container if t is not g
            ):
                continue
            for t in container:
                child = t.find("TrackGroupId")
                if child is not None and child.get("Value") == gid:
                    _validate.set_group_routing(t, None)
            for t in container:
                slots = t.find("Slots")
                if slots is not None:
                    for slot in list(slots):
                        if slot.tag == "GroupTrackSlot" and slot.get("Id") == gid:
                            slots.remove(slot)
            container.remove(g)
        for routing in self.tree.iter():
            target = routing.find("Target")
            if target is None:
                continue
            value = target.get("Value", "")
            if f"Track.{tid}" not in value:
                continue
            target.set("Value", "AudioOut/Main" if value.startswith("AudioOut") else "AudioIn/None")
            up = routing.find("UpperDisplayString")
            low = routing.find("LowerDisplayString")
            if up is not None:
                up.set("Value", "Master" if value.startswith("AudioOut") else "No Input")
            if low is not None:
                low.set("Value", "")

    def _sync_slots(self, el: ET.Element) -> None:
        """Give a copied track exactly one session/freeze slot per scene."""
        scenes = self.root.find("Scenes")
        n = len(list(scenes)) if scenes is not None else 0
        if not n:
            return
        for path in ("DeviceChain/MainSequencer/ClipSlotList",
                     "DeviceChain/FreezeSequencer/ClipSlotList"):
            container = el.find(path)
            if container is None:
                continue
            slots = list(container)
            if len(slots) == n:
                continue
            if len(slots) > n:
                for slot in slots[n:]:
                    container.remove(slot)
                continue
            # grow by cloning the last empty slot so the shape stays schema-exact
            proto = slots[-1] if slots else None
            if proto is None:
                for sibling in self.root.find("Tracks"):
                    if sibling is el or sibling.tag not in ("MidiTrack", "AudioTrack"):
                        continue
                    cand = sibling.find(path)
                    if cand is not None and len(list(cand)):
                        proto = list(cand)[0]
                        break
            if proto is None:
                continue
            for i in range(len(slots), n):
                new = copy.deepcopy(proto)
                new.set("Id", str(i))
                value = new.find("ClipSlot/Value")
                if value is not None:
                    for child in list(value):
                        value.remove(child)
                container.append(new)

    def _sync_sends(self, el: ET.Element, values: Sequence[float] = ()) -> int:
        """Match TrackSendHolder count to the return-track count, then set it.

        Returns the number of holders added.  Growth clones an existing holder,
        which duplicates its global target Ids, so the caller must renumber the
        track whenever the return value is non-zero.
        """
        container = self.root.find("Tracks")
        if container is None:
            return 0
        n_returns = len([t for t in container if t.tag == "ReturnTrack"])
        sends = el.find("DeviceChain/Mixer/Sends")
        if sends is None:
            return 0
        holders = list(sends)
        before = len(holders)
        proto = holders[0] if holders else None
        if proto is None and len(holders) < n_returns:
            for new in templates.send_holders(n_returns):
                sends.append(new)
                holders.append(new)
        while len(holders) < n_returns and proto is not None:
            new = copy.deepcopy(proto)
            new.set("Id", str(len(holders)))
            man = new.find("Send/Manual")
            if man is not None:
                man.set("Value", _num(0.0003162277571))
            sends.append(new)
            holders.append(new)
        while len(holders) > n_returns:
            sends.remove(holders.pop())
        if values:
            self._set_sends(el, values)
        return len(holders) - before

    def set_track_enabled(self, name: str, on: bool) -> None:
        t = self.track(name).element
        sp = t.find("DeviceChain/Mixer/Speaker/Manual")
        if sp is not None:
            sp.set("Value", "true" if on else "false")

    def mute_except(self, names) -> None:
        names = set(names)
        for t in self.tracks():
            if t.kind in ("MidiTrack", "AudioTrack"):
                self.set_track_enabled(t.name, t.name in names)

    def set_track_volume(self, name: str, db: float) -> None:
        self._set_volume(self.track(name).element, db)

    def set_track_sends(self, name: str, sends: Sequence[float]) -> None:
        self._set_sends(self.track(name).element, sends)

    def clear_clips(self, track: TrackInfo | str) -> None:
        t = track.element if isinstance(track, TrackInfo) else self.track(track).element
        events = t.find("DeviceChain/MainSequencer/ClipTimeable/ArrangerAutomation/Events")
        if events is not None:
            for child in list(events):
                events.remove(child)

    # -- devices ----------------------------------------------------------
    def add_device(self, track: TrackInfo | str, preset_path: str,
                   tag: str | None = None) -> ET.Element:
        dev = load_adv_device(preset_path, tag)
        return self.add_device_element(track, dev)

    def add_master_device(self, preset_path: str, tag: str | None = None) -> ET.Element:
        dev = load_adv_device(preset_path, tag)
        devices = _validate.master_devices(self.tree)
        if devices is None:
            raise ValueError("master has no device chain")
        _validate.strip_unsupported_members(dev, self.minor_version())
        self.ids.renumber(dev, threshold=0)   # presets use 0 placeholders
        dev.set("Id", str(_validate.next_free_list_id(devices)))
        devices.append(dev)
        return dev

    def add_device_element(self, track: TrackInfo | str, dev: ET.Element) -> ET.Element:
        t = track.element if isinstance(track, TrackInfo) else self.track(track).element
        devices = t.find("DeviceChain/DeviceChain/Devices")
        if devices is None:
            raise ValueError("track has no device chain")
        if dev.tag == "GroupDevicePreset":
            dev = _rack_from_group_preset(dev, "<in-memory preset>")
        if dev.tag.endswith("BranchPreset") or dev.tag == "AbletonDevicePreset":
            raise ValueError(
                f"<{dev.tag}> is a rack branch, not a device; load the .adg with "
                "load_adv_device()")
        _validate.strip_unsupported_members(dev, self.minor_version())
        self.ids.renumber(dev, threshold=0)   # presets use 0 placeholders
        dev.set("Id", str(_validate.next_free_list_id(devices)))
        devices.append(dev)
        return dev

    def devices(self, track: TrackInfo | str) -> list[ET.Element]:
        t = track.element if isinstance(track, TrackInfo) else self.track(track).element
        devs = t.find("DeviceChain/DeviceChain/Devices")
        return list(devs) if devs is not None else []

    def set_param(self, device: ET.Element, tag: str, value: float | int | str) -> None:
        el = device.find(tag)
        if el is None:
            raise KeyError(tag)
        man = el.find("Manual")
        target = man if man is not None else el
        old = target.get("Value")
        new = str(value)
        # Live rejects "1.0" where the schema expects an int node.  Preserve the
        # existing literal type when the old value was an integer.
        if old is not None and re.fullmatch(r"-?\d+", old):
            try:
                f = float(value)
                if f.is_integer():
                    new = str(int(f))
            except (TypeError, ValueError):
                pass
        target.set("Value", new)

    def get_param(self, device: ET.Element, tag: str):
        el = device.find(tag)
        if el is None:
            return None
        man = el.find("Manual")
        return man.get("Value") if man is not None else el.get("Value")

    # -- clips ------------------------------------------------------------
    def add_clip(self, track: TrackInfo | str, notes: Iterable[dict],
                 name: str = "Clip", start_bar: float = 1.0, bars: float = 8.0,
                 loop_bars: float = 8.0, color: int = 8,
                 template: str | None = None) -> ET.Element:
        """Add an arrangement clip whose placement matches Live's invariants.

        ``Time``, ``CurrentStart`` and ``CurrentEnd`` are written as
        ``start``, ``start``, ``start + bars*4`` beats (Live writes
        Time == CurrentStart on every arrangement clip), the clip gets the next
        free per-track clip Id, and the Events list is re-sorted by Time.
        """
        t = track.element if isinstance(track, TrackInfo) else self.track(track).element
        events = t.find("DeviceChain/MainSequencer/ClipTimeable/ArrangerAutomation/Events")
        if events is None:
            raise ValueError("track has no arrangement events")
        start = _validate.snap_time((start_bar - 1) * 4.0)
        length = _validate.snap_time(bars * 4.0)
        loop_len = _validate.snap_time(loop_bars * 4.0)

        if template is not None:
            with open(template, encoding="utf-8") as fh:
                clip = ET.fromstring(fh.read())
            _validate.strip_unsupported_members(clip, self.minor_version())
            clip.set("Id", str(_validate.next_free_list_id(events)))
            clip.set("Time", _num(start))
            clip.find("CurrentStart").set("Value", _num(start))
            clip.find("CurrentEnd").set("Value", _num(start + length))
            loop = clip.find("Loop")
            loop.find("LoopStart").set("Value", "0")
            loop.find("LoopEnd").set("Value", _num(loop_len))
            loop.find("OutMarker").set("Value", _num(loop_len))
            loop.find("HiddenLoopStart").set("Value", "0")
            loop.find("HiddenLoopEnd").set("Value", "4")
            clip.find("Name").set("Value", name)
            clip.find("Color").set("Value", str(color))
            clip.find("ScrollerTimePreserver/RightTime").set("Value", _num(length))
            ts = clip.find("TimeSelection")
            if ts is not None:
                ts.find("AnchorTime").set("Value", "0")
                ts.find("OtherTime").set("Value", "0")
            self._copy_song_scale(clip)
            keytracks = clip.find("Notes/KeyTracks")
            if keytracks is not None:
                for child in list(keytracks):
                    keytracks.remove(child)
            groups: dict[int, list[dict]] = {}
            for n in notes:
                groups.setdefault(int(n["pitch"]), []).append(n)
            nid = 1
            for i, pitch in enumerate(sorted(groups)):
                kt = ET.SubElement(keytracks, "KeyTrack", {"Id": str(i)})
                nel = ET.SubElement(kt, "Notes")
                for n in sorted(groups[pitch], key=lambda x: x["start"]):
                    ET.SubElement(nel, "MidiNoteEvent", {
                        "Time": _num(_validate.snap_time(float(n["start"]))),
                        "Duration": _num(_validate.snap_time(float(n.get("duration", 0.5)))),
                        "Velocity": str(int(min(max(float(n.get("velocity", 100)), 1), 127))),
                        "OffVelocity": "64",
                        "Probability": "1",
                        "IsEnabled": "true",
                        "NoteId": str(nid),
                    })
                    nid += 1
                ET.SubElement(kt, "MidiKey", {"Value": str(pitch)})
            gen = clip.find("Notes/NoteIdGenerator/NextId")
            if gen is not None:
                gen.set("Value", str(nid))
        else:
            note_tuples = [
                (float(n["start"]), float(n.get("duration", 0.5)),
                 int(n["pitch"]), int(n.get("velocity", 100)))
                for n in notes
            ]
            clip = _validate.make_midi_clip(
                _validate.next_free_list_id(events),
                note_tuples,
                length,
                name=name,
                color=color,
                loop_end=loop_len,
                arrangement_start=start,
            )
            self._copy_song_scale(clip)

        events.append(clip)
        events[:] = sorted(events, key=lambda c: _validate._float(c.get("Time"), 0.0)
                           if c.tag in ("MidiClip", "AudioClip") else 0.0)
        return clip

    def add_audio_clip(self, track: TrackInfo | str, sample_path: str,
                       name: str = "Clip", start_bar: float = 1.0,
                       length_beats: float | None = None, loop: bool = False,
                       gain_db: float = 0.0, source_offset_seconds: float = 0.0,
                       template: str | None = None) -> ET.Element:
        """Add an arrangement ``AudioClip`` playing ``sample_path``.

        Duration is read from a PCM WAV with the standard library.  For any
        other container pass ``length_beats`` explicitly.  ``IsWarped`` is
        always false: this plays the sample at its native rate and
        ``length_beats`` only trims the clip's visible/loop window, it does not
        time-stretch.
        """
        del gain_db, source_offset_seconds  # accepted for API compatibility
        t = track.element if isinstance(track, TrackInfo) else self.track(track).element
        events = t.find("DeviceChain/MainSequencer/Sample/ArrangerAutomation/Events")
        if events is None:
            raise ValueError("track has no arrangement events (not an audio track?)")
        start = _validate.snap_time((start_bar - 1) * 4.0)

        info = _wav_info(sample_path)
        if length_beats is None and info is None:
            raise ValueError(
                f"cannot read a duration from {sample_path!r} without a decoder; "
                "pass length_beats explicitly")
        try:
            tempo_mixer = self.master_track().find("DeviceChain/Mixer/Tempo/Manual")
        except ValueError:
            tempo_mixer = None
        bpm = _validate._float(tempo_mixer.get("Value"), 120.0) if tempo_mixer is not None else 120.0
        if length_beats is not None:
            length = _validate.snap_time(length_beats)
        else:
            frames, rate = info
            sample_beats = frames / rate * bpm / 60.0
            length = _validate.snap_time(sample_beats)

        if template is not None:
            with open(template, encoding="utf-8") as fh:
                clip = ET.fromstring(fh.read())
            _validate.strip_unsupported_members(clip, self.minor_version())
            clip.set("Id", str(_validate.next_free_list_id(events)))
        else:
            clip = templates.audio_clip(
                clip_id=_validate.next_free_list_id(events),
                length=length,
                name=name,
                time=start,
                loop=loop,
            )
        clip.set("Time", _num(start))
        clip.find("CurrentStart").set("Value", _num(start))
        clip.find("CurrentEnd").set("Value", _num(start + length))
        loop_el = clip.find("Loop")
        loop_el.find("LoopStart").set("Value", "0")
        loop_el.find("LoopEnd").set("Value", _num(length))
        loop_el.find("LoopOn").set("Value", "true" if loop else "false")
        loop_el.find("OutMarker").set("Value", _num(length))
        clip.find("Name").set("Value", name)
        clip.find("ScrollerTimePreserver/RightTime").set("Value", _num(length))

        sref = clip.find("SampleRef")
        fref = sref.find("FileRef")
        file_size = os.path.getsize(sample_path) if os.path.exists(sample_path) else 0
        for k, v in (("RelativePathType", "1"), ("RelativePath", os.path.basename(sample_path)),
                     ("Path", sample_path), ("Type", "2"), ("LivePackName", ""),
                     ("LivePackId", ""), ("OriginalFileSize", str(file_size))):
            el = fref.find(k)
            if el is None:
                el = ET.SubElement(fref, k)
            el.set("Value", v)
        frames, rate = info if info is not None else (int(length), 44100)
        dd = sref.find("DefaultDuration")
        if dd is not None:
            dd.set("Value", str(int(frames)))
        dsr = sref.find("DefaultSampleRate")
        if dsr is not None:
            dsr.set("Value", f"{rate:g}")
        warp = sref.find("SampleWarpProperties/IsWarped")
        if warp is None:
            warp = clip.find("IsWarped")
        if warp is not None:
            warp.set("Value", "false")

        events.append(clip)
        events[:] = sorted(events, key=lambda c: _validate._float(c.get("Time"), 0.0)
                           if c.tag in ("MidiClip", "AudioClip") else 0.0)
        return clip

    def _copy_song_scale(self, clip: ET.Element) -> None:
        """Copy the song scale into a clip in the document's own dialect."""
        song = self.root.find("ScaleInformation")
        if song is None:
            return
        sk = clip.find("ScaleInformation")
        if sk is None:
            sk = ET.Element("ScaleInformation")
            anchor = clip.find("Notes")
            pos = list(clip).index(anchor) + 1 if anchor is not None else len(clip)
            clip.insert(pos, sk)
        for tag in ("Root", "RootNote"):
            src = song.find(tag)
            if src is None:
                continue
            dst = sk.find(tag)
            if dst is None:
                dst = sk.find("Root" if tag == "RootNote" else "RootNote")
                if dst is not None:
                    dst.tag = tag
                else:
                    dst = ET.SubElement(sk, tag)
            dst.set("Value", src.get("Value", "0"))
        nm_song = song.find("Name")
        if nm_song is not None:
            nm_clip = sk.find("Name")
            if nm_clip is None:
                nm_clip = ET.SubElement(sk, "Name")
            nm_clip.set("Value", nm_song.get("Value", "0"))

    def clips(self, track: TrackInfo | str) -> list[ET.Element]:
        t = track.element if isinstance(track, TrackInfo) else self.track(track).element
        events = t.find("DeviceChain/MainSequencer/ClipTimeable/ArrangerAutomation/Events")
        return [c for c in events if c.tag == "MidiClip"] if events is not None else []

    # -- MPE -------------------------------------------------------------
    def add_per_note_events(self, clip: ET.Element, note_id: int, cc: int,
                            events: Sequence[tuple[float, float]],
                            list_id: int | None = None) -> ET.Element:
        """Attach one MPE expression lane (CC=-2 bend, -1 pressure, 74 slide).

        Validates the CC, clamps values to the dimension's range, snaps offsets
        to Live's grid and clamps them to the note's duration.  ``list_id``
        defaults to the next free id in the clip so repeated calls (or a second
        glissando pass) cannot collide.
        """
        return _validate.add_per_note_events(
            clip, note_id=note_id, cc=cc, events=list(events), list_id=list_id)

    def glissando(self, clip: ET.Element, bend_range: float = 96.0,
                  start: float = 0.69, curve: float = -0.35,
                  max_gap: float = 1.0, only_leaps: int = 0) -> int:
        """Write the Glissando MIDI Tool's result as MPE pitch bend.

        Each note bends towards the next note's pitch during the final
        ``(1-start)`` portion of its own length, so the handover lands on pitch.
        Returns the number of glide lanes written.
        """
        keytracks = clip.findall("Notes/KeyTracks/KeyTrack")
        notes = []
        for kt in keytracks:
            key = int(kt.find("MidiKey").get("Value"))
            for ev in kt.findall("Notes/MidiNoteEvent"):
                notes.append({
                    "id": int(ev.get("NoteId")),
                    "t": float(ev.get("Time")),
                    "d": float(ev.get("Duration")),
                    "p": key,
                })
        notes.sort(key=lambda n: (n["t"], n["p"]))
        # remove old bend lanes
        store = clip.find("Notes/PerNoteEventStore/EventLists")
        if store is not None:
            for lst in list(store):
                if lst.get("CC") == "-2":
                    store.remove(lst)
        count = 0
        for i, n in enumerate(notes[:-1]):
            nxt = notes[i + 1]
            diff = nxt["p"] - n["p"]
            gap = nxt["t"] - (n["t"] + n["d"])
            if diff == 0 or abs(diff) < only_leaps or gap > max_gap:
                continue
            end = n["d"]
            if end <= 0:
                continue
            begin = max(0.0, min(start, 0.95) * end)
            peak = 8192.0 * diff / bend_range
            pts = [(0.0, 0.0), (begin, 0.0)]
            steps = 6
            for k in range(1, steps + 1):
                u = k / steps
                # ease curve: negative = slower start, faster end
                shaped = u ** (1.0 + max(-0.9, min(0.9, curve)))
                off = begin + u * (end - begin)
                pts.append((min(off, end), peak * shaped))
            self.add_per_note_events(clip, n["id"], -2, pts)
            count += 1
        return count

    # -- helpers ----------------------------------------------------------
    @staticmethod
    def _set_name(track: ET.Element, name: str) -> None:
        track.find("Name/EffectiveName").set("Value", name)
        track.find("Name/UserName").set("Value", name)

    @staticmethod
    def _set_color(track: ET.Element, color: int) -> None:
        track.find("Color").set("Value", str(color))

    @staticmethod
    def _set_text(parent: ET.Element, tag: str, value: str) -> None:
        el = parent.find(tag)
        if el is not None:
            el.set("Value", value)

    @staticmethod
    def _set_value(parent: ET.Element, tag: str, value: str) -> None:
        el = parent.find(tag)
        if el is None:
            el = ET.SubElement(parent, tag)
        el.set("Value", value)

    @staticmethod
    def _set_volume(track: ET.Element, db: float) -> None:
        gain = 10 ** (db / 20.0)
        vol = track.find("DeviceChain/Mixer/Volume/Manual")
        if vol is not None:
            vol.set("Value", _num(gain))

    @staticmethod
    def _set_sends(track: ET.Element, sends: Sequence[float]) -> None:
        holders = track.findall("DeviceChain/Mixer/Sends/TrackSendHolder")
        floor = 0.0003162277571
        for i, holder in enumerate(holders):
            man = holder.find("Send/Manual")
            if man is None:
                continue
            val = sends[i] if i < len(sends) else floor
            man.set("Value", _num(max(float(val), floor)))

    def _route_main(self, track: ET.Element) -> None:
        routing = track.find("DeviceChain/AudioOutputRouting")
        if routing is None:
            return
        for child in list(routing):
            routing.remove(child)
        ET.SubElement(routing, "Target", {"Value": "AudioOut/Main"})
        ET.SubElement(routing, "UpperDisplayString", {"Value": "Master"})
        ET.SubElement(routing, "LowerDisplayString", {"Value": ""})
        mpe = ET.SubElement(routing, "MpeSettings")
        ET.SubElement(mpe, "ZoneType", {"Value": "0"})
        ET.SubElement(mpe, "FirstNoteChannel", {"Value": "1"})
        ET.SubElement(mpe, "LastNoteChannel", {"Value": "15"})
        # 12.3-only member: 12.0_12049 and 11.x have no such element, so a
        # track written into those files must not advertise it.
        key = _validate.schema_version_key(self.minor_version())
        template = _validate.schema_version_key(_validate.TEMPLATE_SCHEMA_VERSION)
        if key is None or template is None or key >= template:
            ET.SubElement(routing, "MpePitchBendUsesTuning", {"Value": "true"})

    def summary(self) -> str:
        lines = []
        for t in self.tracks():
            devs = [d.tag for d in self.devices(t)]
            clips = self.clips(t)
            lines.append(f"{t.kind} {t.name!r}: devices={devs} clips={len(clips)}")
        return "\n".join(lines)


def _wav_info(path: str) -> tuple[int, int] | None:
    """``(frames, sample_rate)`` from a PCM WAV, or None for other containers."""
    try:
        with wave.open(path, "rb") as fh:
            return fh.getnframes(), fh.getframerate()
    except (wave.Error, EOFError, OSError):
        return None
