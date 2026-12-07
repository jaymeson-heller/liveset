"""Synthetic .als elements used when no template file is supplied.

Nothing in this module is copied from an Ableton installation or from a Live
project.  The builders emit the smallest element tree that satisfies the
structure ``liveset.alslib.validate`` enforces, in the member order documented
in ``docs/format.md``: the Id-bearing members, the mixer, the sequencer
containers and the routing blocks that the rest of the library reads and
writes.

They are intended for tests, for growing a set programmatically and for
repairing a set that has lost a track.  For production work where Live must
open the result with complete device state, pass your own ``template=`` file to
``LiveSet.add_midi_track`` and friends.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET


class _Ids:
    """Placeholder global Ids, unique within one built tree.

    Every element inserted into a document is renumbered by ``IdPool``, so the
    values only have to be unique while the element is being assembled.
    """

    def __init__(self) -> None:
        self.n = 0

    def take(self) -> str:
        self.n += 1
        return str(self.n)


def _val(parent: ET.Element, tag: str, value) -> ET.Element:
    el = ET.SubElement(parent, tag)
    el.set("Value", str(value))
    return el


def _target(parent: ET.Element, tag: str, ids: _Ids) -> ET.Element:
    el = ET.SubElement(parent, tag, {"Id": ids.take()})
    _val(el, "LockEnvelope", 0)
    return el


def _param(parent: ET.Element, tag: str, value, ids: _Ids, *,
           minimum=0, maximum=1, modulation: bool = True) -> ET.Element:
    el = ET.SubElement(parent, tag)
    _val(el, "LomId", 0)
    _val(el, "Manual", value)
    rng = ET.SubElement(el, "MidiControllerRange")
    _val(rng, "Min", minimum)
    _val(rng, "Max", maximum)
    _target(el, "AutomationTarget", ids)
    if modulation:
        _target(el, "ModulationTarget", ids)
    return el


def _on_off(parent: ET.Element, tag: str, value, ids: _Ids) -> ET.Element:
    el = ET.SubElement(parent, tag)
    _val(el, "LomId", 0)
    _val(el, "Manual", value)
    _target(el, "AutomationTarget", ids)
    thresholds = ET.SubElement(el, "MidiCCOnOffThresholds")
    _val(thresholds, "Min", 64)
    _val(thresholds, "Max", 127)
    return el


def _routing(parent: ET.Element, tag: str, target: str, upper: str, lower: str,
             ids: _Ids) -> ET.Element:
    el = ET.SubElement(parent, tag)
    _val(el, "Target", target)
    _val(el, "UpperDisplayString", upper)
    _val(el, "LowerDisplayString", lower)
    mpe = ET.SubElement(el, "MpeSettings")
    _val(mpe, "ZoneType", 0)
    _val(mpe, "FirstNoteChannel", 1)
    _val(mpe, "LastNoteChannel", 15)
    _val(el, "MpePitchBendUsesTuning", "true")
    return el


def _set_val(parent: ET.Element, tag: str, value) -> ET.Element:
    el = parent.find(tag)
    if el is None:
        el = ET.SubElement(parent, tag)
    el.set("Value", str(value))
    return el


def _name(parent: ET.Element, name: str) -> ET.Element:
    el = parent.find("Name")
    if el is None:
        el = ET.SubElement(parent, "Name")
    _set_val(el, "EffectiveName", name)
    _set_val(el, "UserName", name)
    _set_val(el, "Annotation", "")
    _set_val(el, "MemorizedFirstClipName", "")
    return el


def send_holder(index: int, value: float = 0.0003162277571,
                ids: _Ids | None = None) -> ET.Element:
    """One ``TrackSendHolder``; also the growth prototype for ``Sends``."""
    ids = ids or _Ids()
    el = ET.Element("TrackSendHolder", {"Id": str(index)})
    send = ET.SubElement(el, "Send")
    _val(send, "LomId", 0)
    _val(send, "Manual", value)
    rng = ET.SubElement(send, "MidiControllerRange")
    _val(rng, "Min", 0.0003162277571)
    _val(rng, "Max", 1)
    _target(send, "AutomationTarget", ids)
    _target(send, "ModulationTarget", ids)
    _val(el, "EnabledByUser", "true")
    return el


def send_holders(count: int) -> list[ET.Element]:
    """``count`` send holders with globally unique placeholder target ids."""
    ids = _Ids()
    return [send_holder(i, ids=ids) for i in range(count)]


def _mixer(parent: ET.Element, ids: _Ids, *, master: bool = False) -> ET.Element:
    mixer = ET.SubElement(parent, "Mixer")
    _val(mixer, "LomId", 0)
    _val(mixer, "LomIdView", 0)
    _val(mixer, "IsExpanded", "true")
    _val(mixer, "BreakoutIsExpanded", "false")
    _on_off(mixer, "On", "true", ids)
    _val(mixer, "ModulationSourceCount", 0)
    ET.SubElement(mixer, "ParametersListWrapper", {"LomId": "0"})
    _target(mixer, "Pointee", ids)
    _val(mixer, "LastSelectedTimeableIndex", 0)
    _val(mixer, "LastSelectedClipEnvelopeIndex", 0)
    ET.SubElement(ET.SubElement(mixer, "LastPresetRef"), "Value")
    ET.SubElement(mixer, "LockedScripts")
    _val(mixer, "IsFolded", "false")
    _val(mixer, "ShouldShowPresetName", "false")
    _val(mixer, "UserName", "")
    _val(mixer, "Annotation", "")
    ET.SubElement(ET.SubElement(mixer, "SourceContext"), "Value")
    _val(mixer, "MpePitchBendUsesTuning", "true")
    _val(mixer, "ViewData", "{}")
    ET.SubElement(mixer, "Sends")
    _on_off(mixer, "Speaker", "true", ids)
    _val(mixer, "SoloSink", "false")
    _val(mixer, "PanMode", 0)
    _param(mixer, "Pan", 0, ids, minimum=-1, maximum=1)
    _param(mixer, "SplitStereoPanL", -1, ids, minimum=-1, maximum=1)
    _param(mixer, "SplitStereoPanR", 1, ids, minimum=-1, maximum=1)
    _param(mixer, "Volume", 1, ids, minimum=0.0003162277571,
           maximum=1.99526203 if not master else 1.99526203)
    _param(mixer, "CrossFadeState", 1, ids, minimum=0, maximum=2,
           modulation=False)
    ET.SubElement(mixer, "SendsListWrapper", {"LomId": "0"})
    if master:
        tempo = ET.SubElement(mixer, "Tempo")
        _val(tempo, "LomId", 0)
        _val(tempo, "Manual", 120)
        rng = ET.SubElement(tempo, "MidiControllerRange")
        _val(rng, "Min", 60)
        _val(rng, "Max", 200)
        _target(tempo, "AutomationTarget", ids)
        _target(tempo, "ModulationTarget", ids)
    return mixer


def _modulation_lanes(parent: ET.Element, ids: _Ids) -> None:
    """The eight audio modulation targets a stamped/audio sequencer carries."""
    for tag in (
        "VolumeModulationTarget",
        "TranspositionModulationTarget",
        "TransientEnvelopeModulationTarget",
        "GrainSizeModulationTarget",
        "FluxModulationTarget",
        "SampleOffsetModulationTarget",
        "ComplexProFormantsModulationTarget",
        "ComplexProEnvelopeModulationTarget",
    ):
        _target(parent, tag, ids)
    _val(parent, "PitchViewScrollPosition", -1073741824)
    _val(parent, "SampleOffsetModulationScrollPosition", -1073741824)


def _recorder(parent: ET.Element) -> None:
    rec = ET.SubElement(parent, "Recorder")
    _val(rec, "IsArmed", "false")
    _val(rec, "TakeCounter", 1)


def _sequencer(parent: ET.Element, tag: str, ids: _Ids, *, scenes: int,
               clip_container: str, with_slots: bool) -> ET.Element:
    seq = ET.SubElement(parent, tag)
    _val(seq, "LomId", 0)
    _val(seq, "LomIdView", 0)
    _val(seq, "IsExpanded", "true")
    _val(seq, "BreakoutIsExpanded", "false")
    _on_off(seq, "On", "true", ids)
    _val(seq, "ModulationSourceCount", 0)
    ET.SubElement(seq, "ParametersListWrapper", {"LomId": "0"})
    _target(seq, "Pointee", ids)
    _val(seq, "LastSelectedTimeableIndex", 0)
    _val(seq, "LastSelectedClipEnvelopeIndex", 0)
    ET.SubElement(ET.SubElement(seq, "LastPresetRef"), "Value")
    ET.SubElement(seq, "LockedScripts")
    _val(seq, "IsFolded", "false")
    _val(seq, "ShouldShowPresetName", "false")
    _val(seq, "UserName", "")
    _val(seq, "Annotation", "")
    ET.SubElement(ET.SubElement(seq, "SourceContext"), "Value")
    _val(seq, "MpePitchBendUsesTuning", "true")
    _val(seq, "ViewData", "{}")
    slots = ET.SubElement(seq, "ClipSlotList")
    if with_slots:
        for i in range(scenes):
            slot = ET.SubElement(slots, "ClipSlot", {"Id": str(i)})
            _val(slot, "LomId", 0)
            ET.SubElement(ET.SubElement(slot, "ClipSlot"), "Value")
            _val(slot, "HasStop", "true")
            _val(slot, "NeedRefreeze", "true")
    _val(seq, "MonitoringEnum", 1)
    _val(seq, "KeepRecordMonitoringLatency", "true")
    container = ET.SubElement(seq, clip_container)
    automation = ET.SubElement(container, "ArrangerAutomation")
    ET.SubElement(automation, "Events")
    state = ET.SubElement(automation, "AutomationTransformViewState")
    _val(state, "IsTransformPending", "false")
    ET.SubElement(state, "TimeAndValueTransforms")
    _modulation_lanes(seq, ids)
    _recorder(seq)
    if clip_container == "ClipTimeable":
        ET.SubElement(seq, "MidiControllers")
    return seq


def _track_shell(tag: str, ids: _Ids, *, expanded: bool) -> ET.Element:
    el = ET.Element(tag, {"Id": "0"})
    _val(el, "LomId", 0)
    _val(el, "LomIdView", 0)
    _val(el, "IsContentSelectedInDocument", "false")
    _val(el, "PreferredContentViewMode", 0)
    delay = ET.SubElement(el, "TrackDelay")
    _val(delay, "Value", 0)
    _val(delay, "IsValueSampleBased", "false")
    _name(el, "")
    _val(el, "Color", 8)
    ET.SubElement(ET.SubElement(el, "AutomationEnvelopes"), "Envelopes")
    _val(el, "TrackGroupId", -1)
    _val(el, "TrackUnfolded", "true" if expanded else "false")
    ET.SubElement(el, "DevicesListWrapper", {"LomId": "0"})
    ET.SubElement(el, "ClipSlotsListWrapper", {"LomId": "0"})
    ET.SubElement(el, "ArrangementClipsListWrapper", {"LomId": "0"})
    ET.SubElement(el, "TakeLanesListWrapper", {"LomId": "0"})
    _val(el, "ViewData", "{}")
    take_lanes = ET.SubElement(el, "TakeLanes")
    ET.SubElement(take_lanes, "TakeLanes")
    _val(take_lanes, "AreTakeLanesFolded", "true")
    _val(el, "LinkedTrackGroupId", -1)
    _val(el, "SavedPlayingSlot", -1)
    _val(el, "SavedPlayingOffset", 0)
    _val(el, "Freeze", "false")
    _val(el, "NeedArrangerRefreeze", "true")
    _val(el, "PostProcessFreezeClips", 0)
    return el


def midi_track(*, scenes: int = 0, ids: _Ids | None = None) -> ET.Element:
    """A minimal ``MidiTrack`` with a clip-timeable sequencer."""
    ids = ids or _Ids()
    el = _track_shell("MidiTrack", ids, expanded=True)
    chain = ET.SubElement(el, "DeviceChain")
    _device_chain_common(chain, ids)
    _mixer(chain, ids)
    _sequencer(chain, "MainSequencer", ids, scenes=scenes,
               clip_container="ClipTimeable", with_slots=True)
    _sequencer(chain, "FreezeSequencer", ids, scenes=scenes,
               clip_container="Sample", with_slots=True)
    devices = ET.SubElement(chain, "DeviceChain")
    ET.SubElement(devices, "Devices")
    ET.SubElement(devices, "SignalModulations")
    _val(el, "ReWireDeviceMidiTargetId", 12)
    _val(el, "PitchbendRange", 96)
    _val(el, "IsTuned", "true")
    _val(el, "ControllerLayoutRemoteable", 0)
    layout = ET.SubElement(el, "ControllerLayoutCustomization")
    for tag, value in (("PitchClassSource", 0), ("OctaveSource", 2),
                       ("KeyNoteTarget", 60), ("StepSize", 1),
                       ("OctaveEvery", 12), ("AllowedKeys", 0),
                       ("FillerKeysMapTo", 0)):
        _val(layout, tag, value)
    return el


def audio_track(*, scenes: int = 0, ids: _Ids | None = None) -> ET.Element:
    """A minimal ``AudioTrack`` with a sample sequencer."""
    ids = ids or _Ids()
    el = _track_shell("AudioTrack", ids, expanded=False)
    chain = ET.SubElement(el, "DeviceChain")
    _device_chain_common(chain, ids)
    _mixer(chain, ids)
    _sequencer(chain, "MainSequencer", ids, scenes=scenes,
               clip_container="Sample", with_slots=True)
    _sequencer(chain, "FreezeSequencer", ids, scenes=scenes,
               clip_container="Sample", with_slots=True)
    devices = ET.SubElement(chain, "DeviceChain")
    ET.SubElement(devices, "Devices")
    ET.SubElement(devices, "SignalModulations")
    _val(el, "IsTuned", "true")
    return el


def group_track(*, scenes: int = 0, ids: _Ids | None = None) -> ET.Element:
    """A minimal ``GroupTrack`` with one ``GroupTrackSlot`` per scene."""
    ids = ids or _Ids()
    el = _track_shell("GroupTrack", ids, expanded=True)
    for tag in ("SavedPlayingSlot", "SavedPlayingOffset", "PostProcessFreezeClips"):
        child = el.find(tag)
        if child is not None:
            el.remove(child)
    slots = ET.Element("Slots")
    for i in range(scenes):
        slot = ET.SubElement(slots, "GroupTrackSlot", {"Id": str(i)})
        _val(slot, "LomId", 0)
    position = list(el).index(el.find("LinkedTrackGroupId")) + 1
    el.insert(position, slots)
    chain = ET.SubElement(el, "DeviceChain")
    _device_chain_common(chain, ids)
    _mixer(chain, ids)
    devices = ET.SubElement(chain, "DeviceChain")
    ET.SubElement(devices, "Devices")
    ET.SubElement(devices, "SignalModulations")
    _sequencer(chain, "FreezeSequencer", ids, scenes=scenes,
               clip_container="Sample", with_slots=True)
    return el


def return_track(*, scenes: int = 0, ids: _Ids | None = None) -> ET.Element:
    """A minimal ``ReturnTrack``: mixer and devices, no clip slots."""
    ids = ids or _Ids()
    el = _track_shell("ReturnTrack", ids, expanded=False)
    # Return tracks carry no arranging members.
    for tag in ("SavedPlayingSlot", "SavedPlayingOffset", "Freeze",
                "NeedArrangerRefreeze", "PostProcessFreezeClips"):
        child = el.find(tag)
        if child is not None:
            el.remove(child)
    el.remove(el.find("ArrangementClipsListWrapper"))
    el.remove(el.find("TakeLanesListWrapper"))
    el.remove(el.find("TakeLanes"))
    chain = ET.SubElement(el, "DeviceChain")
    _device_chain_common(chain, ids)
    _mixer(chain, ids)
    devices = ET.SubElement(chain, "DeviceChain")
    ET.SubElement(devices, "Devices")
    ET.SubElement(devices, "SignalModulations")
    _sequencer(chain, "FreezeSequencer", ids, scenes=scenes,
               clip_container="Sample", with_slots=False)
    return el


def _device_chain_common(chain: ET.Element, ids: _Ids) -> None:
    lanes = ET.SubElement(chain, "AutomationLanes")
    inner = ET.SubElement(lanes, "AutomationLanes")
    ET.SubElement(inner, "AutomationLane", {"Id": "0"})
    _val(lanes, "AreAdditionalAutomationLanesFolded", "false")
    chooser = ET.SubElement(chain, "ClipEnvelopeChooserViewState")
    _val(chooser, "SelectedDevice", 0)
    _val(chooser, "SelectedEnvelope", 0)
    _val(chooser, "PreferModulationVisible", "false")
    _routing(chain, "AudioInputRouting", "AudioIn/External/S0", "Ext. In", "1/2", ids)
    _routing(chain, "MidiInputRouting", "MidiIn/External.All/-1", "Ext: All Ins", "", ids)
    _routing(chain, "AudioOutputRouting", "AudioOut/Main", "Master", "", ids)
    _routing(chain, "MidiOutputRouting", "MidiOut/None", "None", "", ids)


def main_track(ids: _Ids | None = None) -> ET.Element:
    """The song's ``MainTrack`` with tempo and master devices."""
    ids = ids or _Ids()
    el = ET.Element("MainTrack")
    _val(el, "LomId", 0)
    _val(el, "LomIdView", 0)
    _val(el, "IsContentSelectedInDocument", "false")
    _val(el, "PreferredContentViewMode", 0)
    delay = ET.SubElement(el, "TrackDelay")
    _val(delay, "Value", 0)
    _val(delay, "IsValueSampleBased", "false")
    name = ET.SubElement(el, "Name")
    _val(name, "EffectiveName", "Main")
    _val(name, "UserName", "")
    _val(name, "Annotation", "")
    _val(name, "MemorizedFirstClipName", "")
    _val(el, "Color", 2)
    ET.SubElement(ET.SubElement(el, "AutomationEnvelopes"), "Envelopes")
    _val(el, "TrackGroupId", -1)
    _val(el, "TrackUnfolded", "true")
    ET.SubElement(el, "DevicesListWrapper", {"LomId": "0"})
    ET.SubElement(el, "ClipSlotsListWrapper", {"LomId": "0"})
    _val(el, "ViewData", "{}")
    _val(el, "LinkedTrackGroupId", -1)
    chain = ET.SubElement(el, "DeviceChain")
    _device_chain_common(chain, ids)
    chain.find("AudioOutputRouting/Target").set("Value", "AudioOut/External/S0")
    chain.find("AudioOutputRouting/UpperDisplayString").set("Value", "Ext. Out")
    chain.find("AudioOutputRouting/LowerDisplayString").set("Value", "1/2")
    _mixer(chain, ids, master=True)
    _sequencer(chain, "FreezeSequencer", ids, scenes=0,
               clip_container="Sample", with_slots=False)
    devices = ET.SubElement(chain, "DeviceChain")
    ET.SubElement(devices, "Devices")
    ET.SubElement(devices, "SignalModulations")
    return el


def empty_set(*, scenes: int = 1) -> ET.Element:
    """A minimal, valid Live 12 document with one MIDI track.

    This is the base for ``LiveSet.new()``.  It contains no device state, no
    samples and no content beyond one empty MIDI track and one scene.
    """
    ids = _Ids()
    root = ET.Element("Ableton", {
        "MajorVersion": "5",
        "MinorVersion": "12.0_12300",
        "Creator": "liveset",
        "Revision": "",
    })
    ls = ET.SubElement(root, "LiveSet")
    next_pointee = ET.SubElement(ls, "NextPointeeId")
    _val(ls, "OverwriteProtectionNumber", 3076)
    _val(ls, "LomId", 0)
    _val(ls, "LomIdView", 0)
    tracks = ET.SubElement(ls, "Tracks")
    first = midi_track(scenes=scenes, ids=ids)
    _name(first, "MIDI")
    tracks.append(first)
    ls.append(main_track(ids))
    ET.SubElement(ls, "SendsPre")
    scene_list = ET.SubElement(ls, "Scenes")
    for i in range(scenes):
        ET.SubElement(scene_list, "Scene", {"Id": str(i)})
    transport = ET.SubElement(ls, "Transport")
    for tag, value in (
        ("PhaseNudgeTempo", 10), ("LoopOn", "false"), ("LoopStart", 8),
        ("LoopLength", 16), ("LoopIsSongStart", "false"), ("CurrentTime", 0),
        ("PunchIn", "false"), ("PunchOut", "false"),
        ("MetronomeTickDuration", 0), ("DrawMode", "false"),
    ):
        _val(transport, tag, value)
    _val(ls, "SessionScrollPos", 0)
    _val(ls, "SelectedBreakpointValue", 0)
    ET.SubElement(ls, "SignalModulations")
    _val(ls, "GlobalQuantisation", 1)
    _val(ls, "AutoQuantisation", 0)
    grid = ET.SubElement(ls, "Grid")
    _val(grid, "FixedNumerator", 1)
    _val(grid, "FixedDenominator", 16)
    _val(grid, "GridIntervalPixel", 20)
    _val(grid, "Ntoles", 2)
    _val(grid, "SnapToGrid", "true")
    _val(grid, "Fixed", "true")
    scale = ET.SubElement(ls, "ScaleInformation")
    _val(scale, "Root", 0)
    _val(scale, "Name", 0)
    _val(ls, "InKey", "true")
    time_selection = ET.SubElement(ls, "TimeSelection")
    _val(time_selection, "AnchorTime", 0)
    _val(time_selection, "OtherTime", 0)
    ET.SubElement(ls, "ExpressionLanes")
    ET.SubElement(ls, "ContentLanes")
    ET.SubElement(ET.SubElement(ls, "Locators"), "Locators")
    ET.SubElement(ls, "TracksListWrapper", {"LomId": "0"})
    ET.SubElement(ls, "VisibleTracksListWrapper", {"LomId": "0"})
    ET.SubElement(ls, "ReturnTracksListWrapper", {"LomId": "0"})
    ET.SubElement(ls, "ScenesListWrapper", {"LomId": "0"})
    ET.SubElement(ls, "CuePointsListWrapper", {"LomId": "0"})
    _val(ls, "SelectedDocumentViewInMainWindow", 0)
    _val(ls, "Annotation", "")
    _val(ls, "SoloOrPflSavedValue", "false")
    _val(ls, "SoloInPlace", "false")
    _val(ls, "CrossfadeCurve", 2)
    _val(ls, "LatencyCompensation", 0)
    _val(ls, "HighlightedTrackIndex", 0)
    groove_pool = ET.SubElement(ls, "GroovePool")
    ET.SubElement(groove_pool, "Grooves")
    _val(groove_pool, "DefaultGrooveId", -1)
    _val(ls, "AutomationMode", 0)
    _val(ls, "SnapAutomationToGrid", "false")
    _val(ls, "ArrangementOverdub", "false")
    _val(ls, "ColorSequenceIndex", 0)
    _val(ls, "AutoColorPickerForPlayerAndGroupTracks", 0)
    _val(ls, "AutoColorPickerForReturnAndMainTracks", 0)
    _val(ls, "ViewData", "{}")
    next_pointee.set("Value", str(ids.n + 1))
    return root


def audio_clip(*, clip_id: int, length: float, name: str = "",
               color: int = 8, time: float = 0.0, loop: bool = False) -> ET.Element:
    """A minimal arrangement ``AudioClip`` with an empty ``SampleRef``."""
    clip = ET.Element("AudioClip", {"Id": str(clip_id), "Time": str(time)})
    _val(clip, "LomId", 0)
    _val(clip, "LomIdView", 0)
    _val(clip, "CurrentStart", time)
    _val(clip, "CurrentEnd", time + length)
    loop_el = ET.SubElement(clip, "Loop")
    _val(loop_el, "LoopStart", 0)
    _val(loop_el, "LoopEnd", length)
    _val(loop_el, "StartRelative", 0)
    _val(loop_el, "LoopOn", "true" if loop else "false")
    _val(loop_el, "OutMarker", length)
    _val(loop_el, "HiddenLoopStart", 0)
    _val(loop_el, "HiddenLoopEnd", 4)
    _val(clip, "Name", name)
    _val(clip, "Annotation", "")
    _val(clip, "Color", color)
    _val(clip, "LaunchMode", 0)
    _val(clip, "LaunchQuantisation", 0)
    ts = ET.SubElement(clip, "TimeSignature")
    tss = ET.SubElement(ts, "TimeSignatures")
    rts = ET.SubElement(tss, "RemoteableTimeSignature", {"Id": "0"})
    _val(rts, "Numerator", 4)
    _val(rts, "Denominator", 4)
    _val(rts, "Time", 0)
    ET.SubElement(ET.SubElement(clip, "Envelopes"), "Envelopes")
    stp = ET.SubElement(clip, "ScrollerTimePreserver")
    _val(stp, "LeftTime", 0)
    _val(stp, "RightTime", length)
    selection = ET.SubElement(clip, "TimeSelection")
    _val(selection, "AnchorTime", 0)
    _val(selection, "OtherTime", 0)
    _val(clip, "Legato", "false")
    _val(clip, "Ram", "false")
    ET.SubElement(ET.SubElement(clip, "GrooveSettings"), "GrooveId").set("Value", "-1")
    _val(clip, "Disabled", "false")
    _val(clip, "VelocityAmount", 0)
    follow = ET.SubElement(clip, "FollowAction")
    for tag, value in (
        ("FollowTime", 4), ("IsLinked", "true"), ("LoopIterations", 1),
        ("FollowActionA", 4), ("FollowActionB", 0), ("FollowChanceA", 100),
        ("FollowChanceB", 0), ("JumpIndexA", 1), ("JumpIndexB", 1),
        ("FollowActionEnabled", "false"),
    ):
        _val(follow, tag, value)
    grid = ET.SubElement(clip, "Grid")
    for tag, value in (
        ("FixedNumerator", 1), ("FixedDenominator", 16), ("GridIntervalPixel", 20),
        ("Ntoles", 2), ("SnapToGrid", "true"), ("Fixed", "false"),
    ):
        _val(grid, tag, value)
    _val(clip, "FreezeStart", 0)
    _val(clip, "FreezeEnd", 0)
    _val(clip, "IsWarped", "false")
    _val(clip, "TakeId", 1)
    sample_ref = ET.SubElement(clip, "SampleRef")
    file_ref = ET.SubElement(sample_ref, "FileRef")
    for tag, value in (
        ("RelativePathType", 1), ("RelativePath", ""), ("Path", ""),
        ("Type", 2), ("LivePackName", ""), ("LivePackId", ""),
        ("OriginalFileSize", 0), ("OriginalCrc", 0),
    ):
        _val(file_ref, tag, value)
    _val(sample_ref, "LastModDate", 0)
    ET.SubElement(ET.SubElement(sample_ref, "SourceContext"), "Value")
    _val(sample_ref, "SampleUsageHint", 0)
    _val(sample_ref, "DefaultDuration", int(length))
    _val(sample_ref, "DefaultSampleRate", 44100)
    onsets = ET.SubElement(clip, "Onsets")
    ET.SubElement(onsets, "UserOnsets")
    _val(onsets, "HasUserOnsets", "false")
    _val(clip, "WarpMode", 0)
    _val(clip, "GranularityTones", 30)
    _val(clip, "GranularityTexture", 65)
    _val(clip, "FluctuationTexture", 25)
    _val(clip, "TransientResolution", 6)
    _val(clip, "TransientLoopMode", 2)
    _val(clip, "TransientEnvelope", 100)
    _val(clip, "ComplexProFormants", 100)
    _val(clip, "ComplexProEnvelope", 128)
    _val(clip, "Sync", "true")
    _val(clip, "HiQ", "true")
    _val(clip, "Fade", "true")
    fades = ET.SubElement(clip, "Fades")
    _val(fades, "FadeInLength", 0)
    _val(fades, "FadeOutLength", 0)
    _val(fades, "ClipFadesAreInitialized", "true")
    _val(fades, "CrossfadeInState", 0)
    for tag in ("FadeInCurveSkew", "FadeInCurveSlope", "FadeOutCurveSkew",
                "FadeOutCurveSlope"):
        _val(fades, tag, 0)
    _val(fades, "IsDefaultFadeIn", "true")
    _val(fades, "IsDefaultFadeOut", "true")
    _val(clip, "PitchCoarse", 0)
    _val(clip, "PitchFine", 0)
    _val(clip, "SampleVolume", 1)
    ET.SubElement(clip, "WarpMarkers")
    ET.SubElement(clip, "SavedWarpMarkersForStretched")
    _val(clip, "MarkersGenerated", "false")
    _val(clip, "IsSongTempoLeader", "false")
    return clip
