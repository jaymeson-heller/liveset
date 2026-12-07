"""Shared synthetic fixtures. No Ableton files, samples or presets are used."""

from __future__ import annotations

import gzip
import xml.etree.ElementTree as ET
from pathlib import Path

from liveset import LiveSet
from liveset import alslib as A

#: A hand-written minimal Live 12 document.  It is intentionally independent of
#: the package's own template builders so loading it proves the reader works on
#: third-party XML.
MINIMAL_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Ableton MajorVersion="5" MinorVersion="12.0_12300" Creator="synthetic" Revision="">
  <LiveSet>
    <NextPointeeId Value="4" />
    <Tracks>
      <MidiTrack Id="0">
        <Name>
          <EffectiveName Value="MIDI" />
          <UserName Value="MIDI" />
          <Annotation Value="" />
          <MemorizedFirstClipName Value="" />
        </Name>
        <Color Value="8" />
        <AutomationEnvelopes><Envelopes /></AutomationEnvelopes>
        <TrackGroupId Value="-1" />
        <TrackUnfolded Value="true" />
        <DeviceChain>
          <AudioOutputRouting>
            <Target Value="AudioOut/Main" />
            <UpperDisplayString Value="Master" />
            <LowerDisplayString Value="" />
          </AudioOutputRouting>
          <Mixer>
            <Sends />
            <Volume>
              <Manual Value="1" />
              <AutomationTarget Id="1" />
              <ModulationTarget Id="2" />
            </Volume>
          </Mixer>
          <MainSequencer>
            <ClipSlotList><ClipSlot Id="0"><LomId Value="0" /><ClipSlot><Value /></ClipSlot><HasStop Value="true" /><NeedRefreeze Value="true" /></ClipSlot></ClipSlotList>
            <ClipTimeable>
              <ArrangerAutomation><Events /></ArrangerAutomation>
            </ClipTimeable>
          </MainSequencer>
          <FreezeSequencer>
            <ClipSlotList><ClipSlot Id="0"><LomId Value="0" /><ClipSlot><Value /></ClipSlot><HasStop Value="true" /><NeedRefreeze Value="true" /></ClipSlot></ClipSlotList>
          </FreezeSequencer>
          <DeviceChain><Devices /></DeviceChain>
        </DeviceChain>
      </MidiTrack>
    </Tracks>
    <MainTrack>
      <Name>
        <EffectiveName Value="Main" />
        <UserName Value="" />
        <Annotation Value="" />
        <MemorizedFirstClipName Value="" />
      </Name>
      <Color Value="2" />
      <AutomationEnvelopes><Envelopes /></AutomationEnvelopes>
      <TrackGroupId Value="-1" />
      <DeviceChain>
        <Mixer>
          <Sends />
          <Tempo>
            <Manual Value="120" />
            <AutomationTarget Id="3" />
          </Tempo>
        </Mixer>
        <DeviceChain><Devices /></DeviceChain>
      </DeviceChain>
    </MainTrack>
    <Scenes><Scene Id="0" /></Scenes>
    <Transport>
      <LoopOn Value="false" />
      <LoopStart Value="0" />
      <LoopLength Value="16" />
    </Transport>
    <ScaleInformation>
      <Root Value="0" />
      <Name Value="0" />
    </ScaleInformation>
  </LiveSet>
</Ableton>
"""


def minimal_tree() -> ET.Element:
    return ET.fromstring(MINIMAL_XML)


def write_minimal(path: Path) -> Path:
    """Write the hand-written document using plain gzip, mtime 0."""
    path.write_bytes(gzip.compress(MINIMAL_XML.encode("utf-8"), compresslevel=9, mtime=0))
    return path


def new_doc() -> LiveSet:
    return LiveSet.new()


def codes(root: ET.Element) -> set[str]:
    return {p.code for p in A.validate(root)}


def audit_codes(root: ET.Element) -> set[str]:
    return {p.code for p in A.audit(root)}


def first_problem(root: ET.Element, code: str) -> A.Problem:
    for problem in A.validate(root) + A.audit(root):
        if problem.code == code:
            return problem
    raise AssertionError(f"no problem with code {code!r}")


def save_tree(root: ET.Element, path: Path) -> None:
    """Write a tree without validating it first (for negative tests)."""
    body = A.XMLDECL + ET.tostring(root, encoding="unicode") + "\n"
    A.save(body, str(path))
