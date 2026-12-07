# The .als format, as `liveset` models it

This is a working description of the parts of an Ableton Live Set that the
library reads, writes and checks. It is not a complete schema. It records the
invariants that are cheap to state and expensive to get wrong.

## Container

A `.als` file is a single-member gzip stream containing UTF-8 XML:

```text
1f 8b 08 00 00 00 00 00 00 03 ...
```

- compression method 8 (deflate);
- mtime 0, so the same document always produces the same header;
- XFL 0 and OS 3, matching what Live writes on Unix;
- one member only, with no filename and no comment.

The XML declaration is:

```xml
<?xml version="1.0" encoding="UTF-8"?>
```

Live ends the document with a newline after `</Ableton>`. `liveset` writes that
newline so a canonical XML round trip is stable.

`alslib.load` accepts either a gzip stream or plain XML, detected from the
first two bytes. `alslib.dumps` always writes the canonical gzip container.
`LiveSet.save` writes the XML declaration, the serialised tree and the trailing
newline, then validates.

## Two Id namespaces

The XML uses `Id` attributes everywhere, but they do not share one namespace.

### Global target Ids

These are governed by `LiveSet/NextPointeeId`:

- `AutomationTarget`
- `ModulationTarget`
- `Pointee`
- `VolumeModulationTarget`
- `TranspositionModulationTarget`
- `TransientEnvelopeModulationTarget`
- `GrainSizeModulationTarget`
- `FluxModulationTarget`
- `SampleOffsetModulationTarget`
- `ComplexProFormantsModulationTarget`
- `ComplexProEnvelopeModulationTarget`
- `ControllerTargets.N`

Rules:

- every Id must be a positive integer (zero and non-integers are refused);
- every Id must be unique across the whole document;
- `NextPointeeId` must be greater than the largest global Id;
- an envelope's `PointeeId` must name an element in this set.

Live keeps headroom in `NextPointeeId` after objects are deleted, so a value
larger than `max + 1` is legal and should be preserved. `IdAllocator` and
`IdPool` start at the declared high-water mark and never reuse an Id already
present anywhere in the document, including local Ids.

### Local list Ids

Everything else is local to its list:

- track Ids (`Tracks` list);
- scene Ids (`Scenes` list);
- clip Ids (per arrangement events list or clip slot);
- `ClipSlot` Ids (per clip-slot list);
- `KeyTrack` Ids (per clip);
- device Ids (per `Devices` list);
- `TrackSendHolder` Ids (per `Sends` list);
- `GroupTrackSlot`, `WarpMarker`, event and automation point Ids.

Reuse across lists is normal and is what Live itself writes. Duplicating an Id
inside one list is "non-unique list ids" and refuses the document. Track and
scene Ids are checked separately because they have more specific messages.

## Track kinds

| Element | Role |
| --- | --- |
| `MidiTrack` | instrument/MIDI track with a clip-timeable sequencer |
| `AudioTrack` | audio track with a sample sequencer |
| `GroupTrack` | mixer bus; children point at it with `TrackGroupId` |
| `ReturnTrack` | return bus; every other track carries one send per return |
| `MainTrack` | Live 12 master track |
| `MasterTrack` | Live 11 master track |

A document must contain exactly one of `MainTrack` and `MasterTrack`. On a
12.x document, `MasterTrack` is refused. On an 11.x document, `MasterTrack` is
the correct spelling. `alslib.master_track()` hides the difference.

## Slots, scenes and sends

- Every `MidiTrack` and `AudioTrack` has one `ClipSlot` in
  `DeviceChain/MainSequencer/ClipSlotList` per scene, and the same number in
  `DeviceChain/FreezeSequencer/ClipSlotList`.
- A `GroupTrack` has one `GroupTrackSlot` per scene under `Slots`. Its freeze
  list may be empty or match the scene count.
- Every track has one `TrackSendHolder` per `ReturnTrack` in the document.
  More sends than returns is refused; fewer is accepted by the validator but
  should be avoided.
- `LiveSet/SendsPre` carries one `SendPreBool` per return. Live tolerates a
  longer list but not a shorter one.
- Return tracks must come after player tracks. A player track after a return
  is refused.

## Group routing

Membership is stored twice:

```xml
<TrackGroupId Value="7" />
```

and:

```xml
<DeviceChain>
  <AudioOutputRouting>
    <Target Value="AudioOut/GroupTrack" />
    <UpperDisplayString Value="Group" />
    <LowerDisplayString Value="" />
  </AudioOutputRouting>
</DeviceChain>
```

A track is grouped when `TrackGroupId >= 0`, and must then use
`AudioOut/GroupTrack`. An ungrouped track uses `AudioOut/Main` with
`UpperDisplayString` set to `Master`. Writing only one of the two leaves a
document that looks grouped in the mixer but routes audio elsewhere.

In the `Tracks` list, the `GroupTrack` must precede its members, and members
must form one contiguous block directly after it. Otherwise Live reports
"Track grouping corrupt". A group with no members is "Empty track group" and
is refused.

## Time and notes

Live snaps note times, durations and per-note offsets to:

```text
1 / 3,843,840 beat
```

That is 960 PPQ multiplied by 4,004 ticks. A value off the grid is rewritten by
Live on open, which makes byte comparisons unstable. `snap_time()` rounds half
away from zero.

MIDI notes are stored under:

```text
Notes/KeyTracks/KeyTrack[@Id]/Notes/MidiNoteEvent
```

with the pitch in `KeyTrack/MidiKey/@Value`. `KeyTrack` Ids are unique per clip
and each `Notes` element may contain only `MidiNoteEvent` children.
`Notes/NoteIdGenerator/NextId` must be greater than the largest note Id.

## Arrangement clips

Every arrangement clip in `ClipTimeable/ArrangerAutomation/Events` carries:

- `Time` equal to `CurrentStart`;
- `CurrentEnd` at or after `Time`;
- events sorted by `Time` within the list;
- a clip Id that is free within that list.

A session clip has `Time` 0 and lives under `ClipSlot/Value`. A non-zero
`Time` on a session clip is audited because Live repairs it on open.

## Automation envelopes

An `AutomationEnvelope` (track automation) or `ClipEnvelope` (clip automation)
has:

```xml
<EnvelopeTarget><PointeeId Value="123" /></EnvelopeTarget>
<Automation>
  <Events>
    <FloatEvent Id="0" Time="0" Value="1" />
  </Events>
</Automation>
```

Rules:

- the target Id must exist in the global namespace;
- an envelope with two or more events must start at time 0 or -63,072,000;
- a `ClipEnvelope` must have at least one event;
- event `Id` values are local to the envelope.

## MPE and per-note expression

Per-note expression lives in:

```text
Notes/PerNoteEventStore/EventLists/PerNoteEventList
```

Each list has one `NoteId`, one `CC` and a list of `PerNoteEvent` values:

| CC | Meaning | Value range |
| --- | --- | --- |
| -2 | per-note pitch bend | -8192 to 8191 |
| -1 | per-note pressure | 0 to 127 |
| 1 to 31, 33 to 119 | ordinary MIDI CC | 0 to 127 |
| 74 | MPE slide (Y axis) | 0 to 127 |

CC 0, 32 and 120 to 128 are dropped by Live on load and are refused. A list
whose `NoteId` matches no note is dangling. Offset times are snapped to the
grid and clamped to the note's duration; a value outside `[0, Duration]` is
audited.

## Scale dialects

Live 12.0 writes a scale name and `RootNote`:

```xml
<ScaleInformation>
  <RootNote Value="4" />
  <Name Value="Minor" />
</ScaleInformation>
```

Live 12.3 and newer writes the integer root and scale enum:

```xml
<ScaleInformation>
  <Root Value="4" />
  <Name Value="1" />
</ScaleInformation>
```

`LiveSet.set_scale` reads the existing dialect and writes it back in the same
form. Clips copy the song scale in the document's dialect.

## Schema introspection

Live ships its serialisation schema as text files under:

```text
/Applications/Ableton Live 12 Suite.app/Contents/App-Resources/Schema/
```

Set `ABLETON_SCHEMA_DIR` to that directory (or the equivalent location on
another platform) to enable schema-aware helpers. The environment variable is
optional and defaults to unset. When it is unset:

- `installed_schema_versions()` returns `[]`;
- `newest_schema_version()` returns `None`;
- `schema_openable()` returns `True` (nothing to compare against);
- `schema_tags()` and `_schema_members()` return `None`;
- `strip_unsupported_members()` uses its measured fallback tag lists;
- the `schema_too_new` and `duplicate_compound_child` audit checks are skipped.

No core check depends on the schema.

## Code reference

`validate()` refuses a document. `audit()` reports damage Live would repair,
drop or reorder. A code may be reported more than once, with a path identifying
each site.

| Code | Kind | Meaning |
| --- | --- | --- |
| `no_liveset` | both | root has no `LiveSet` element |
| `master_track` | validate | 12.x document holds `MasterTrack` |
| `master_track_conflict` | validate | both master spellings present |
| `master_track_missing` | validate | neither master spelling present |
| `next_pointee_missing` | validate | `NextPointeeId` absent or has no `Value` |
| `next_pointee_too_low` | validate | high-water mark does not exceed the largest target Id |
| `target_id_missing` | validate | a global target has no `Id` |
| `target_id_not_int` | validate | a global target Id is not an integer |
| `target_id_zero` | validate | a global target Id is 0 |
| `duplicate_target_id` | validate | a global Id occurs twice |
| `pointee_zero` | validate | an envelope points at Id 0 |
| `orphan_pointee` | validate | an envelope points at no target |
| `no_tracks` | validate | `Tracks` is absent or empty |
| `unknown_track_kind` | validate | `Tracks` holds an unknown element |
| `track_id_missing` | validate | a track has no `Id` |
| `duplicate_track_id` | validate | two tracks share an `Id` |
| `player_after_return` | validate | a player track follows a return |
| `no_player_track` | validate | no audio, MIDI or group track |
| `track_group_orphan` | validate | `TrackGroupId` names no group |
| `group_order` | validate | group does not precede a member in one block |
| `empty_group` | validate | a group has no member tracks |
| `freeze_slot_count` | validate | session and freeze slot counts differ |
| `scene_slot_count` | validate | a track's session slots differ from the scene count |
| `too_many_sends` | validate | a track has more sends than returns |
| `empty_clip_envelope` | validate | `ClipEnvelope` has no events |
| `first_event_time` | validate | an envelope's first event is not 0 or -63072000 |
| `duplicate_note_id` | validate | a note Id repeats inside a clip |
| `dangling_note_list` | validate | a `PerNoteEventList` names no note |
| `bad_cc` | validate | an MPE list uses a CC Live drops |
| `duplicate_note_cc` | validate | a note has two lists for one CC |
| `duplicate_key_track_id` | validate | a `KeyTrack` Id repeats in a clip |
| `key_track_child` | validate | `KeyTrack/Notes` holds a non-note child |
| `duplicate_list_id` | validate | a list holds the same Id twice |
| `branch_id_missing` | validate | a rack branch member has no Id |
| `schema_too_new` | audit | document version is newer than the installed schema |
| `group_routing_mismatch` | audit | group Id and audio routing disagree |
| `group_slot_count` | audit | `GroupTrackSlot` count differs from the scene count |
| `group_freeze_slot_count` | audit | group freeze slots differ from the scene count |
| `duplicate_compound_child` | audit | a scalar member occurs more than once (schema required) |
| `clip_time_mismatch` | audit | clip `Time` differs from `CurrentStart` |
| `clip_end_before_start` | audit | clip `CurrentEnd` is before `Time` |
| `arrangement_unsorted` | audit | arrangement events are not sorted by `Time` |
| `session_clip_time` | audit | session clip has a non-zero `Time` |
| `routing_orphan` | audit | routing names a missing track |
| `sends_pre_count` | audit | `SendsPre` length differs from the return count |
| `note_value_clamp` | audit | velocity, off-velocity or probability is out of range |
| `negative_duration` | audit | note duration is negative |
| `note_off_grid` | audit | note time or duration is off the 1/3,843,840 grid |
| `note_id_generator` | audit | `NoteIdGenerator` is not above the largest note Id |
| `midi_key_range` | audit | `MidiKey` is outside 0 to 127 |
| `per_note_event_bounds` | audit | MPE offset is outside the note's duration |
| `per_note_value_clamp` | audit | MPE value is outside its dimension's range |
| `duplicate_scene_id` | audit | scene Id repeats |
