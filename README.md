# liveset

Read, edit and validate Ableton Live Sets offline, in pure Python.

`liveset` opens a `.als` file, lets you change tempo, scale, tracks, devices,
parameters, clips, MIDI notes, automation and MPE expression, then writes the
file back in the same canonical gzip container Live uses. It also runs 54
checks: 34 load-time refusals and 20 audit findings, so you can find the
problems Live would otherwise report with a vague dialog or silently repair on
open.

- Python 3.11 and newer.
- Standard library only. No runtime dependencies.
- No Ableton installation required for reading, editing or validating.
- No `.als`, sample, preset or device state is bundled with the package.

## Why

An `.als` file is gzipped XML, but the XML has two independent Id namespaces
and a set of load-time invariants that Live enforces without explaining them.

The **global** namespace covers automation targets, modulation targets, rack
pointees and controller targets. `LiveSet/NextPointeeId` is the high-water mark
for that namespace and must be greater than every global Id. The **local**
namespace covers track Ids, clip Ids, clip-slot Ids, device Ids, KeyTrack Ids
and event Ids. They are scoped to their list and are expected to repeat across
tracks. A tool that treats both as one namespace creates collisions and Live
refuses the file with "non-unique list ids" or drops envelopes on load.

On top of that, Live requires group membership to be written twice (the
`TrackGroupId` and the audio output routing), one session and freeze slot per
scene, one send per return track, note times on a 1/3,843,840-beat grid, a
first envelope event at beat 0 or -63,072,000, a valid MPE CC number, and only
`MidiNoteEvent` children under a KeyTrack. None of this is checked by an XML
parser, and most of it fails only when the set is opened.

`liveset` encodes those rules once and reports them as stable codes with the
element path that caused the problem.

## Install

```console
pip install liveset
```

From a checkout:

```console
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
```

For development:

```console
pip install -e . pytest ruff build
pytest -q
```

## Quickstart

```python
from liveset import LiveSet, midi_note

doc = LiveSet.load("song.als")

doc.set_tempo(132)
doc.set_scale("E", "minor")

track = doc.add_midi_track("BASS", color=14)
doc.add_clip(
    track,
    [midi_note("E1", 0, 1, 110), midi_note("E1", 2, 1, 100)],
    name="BASS 01",
    start_bar=1,
    bars=8,
)

doc.save("song-edit.als")
```

`save()` validates first and raises `ValueError` with the first problems rather
than writing a set Live would refuse. Pass `validate=False` when you want to
inspect or repair an invalid document.

## CLI

```console
liveset validate song.als
liveset roundtrip song.als
liveset roundtrip song.als --check
```

`liveset validate` prints one line per problem as `CODE path message` and exits
1 if any problem is found. A clean file prints nothing to stdout and exits 0.
A file that cannot be read or parsed exits 2.

```text
duplicate_target_id Ableton/LiveSet/MainTrack/DeviceChain/Mixer/Tempo/ModulationTarget[1] Id 845 used by <AutomationTarget> and <ModulationTarget>
group_order Ableton/LiveSet/Tracks/MidiTrack[1] group 2 does not precede member track 1 in one contiguous block; Live reports 'Track grouping corrupt'
```

`liveset roundtrip` loads the file, saves it to a temporary directory twice and
reports whether the canonical XML survived the load/save cycle, whether the
writer is deterministic, and whether the saved bytes match the input. It exits
1 on any mismatch. `--check` additionally runs the validator on the saved copy
and exits 1 if it reports a problem.

A file written by `liveset` round-trips with `bytes: identical`. A file written
by Live itself normally reports `bytes: differ` even when the XML is identical,
because Live's deflate stream uses different compression settings. That is not
data loss; it is the container being canonicalised.

## API

```python
from liveset import LiveSet, midi_note

doc = LiveSet.new()                 # minimal set: one MIDI track, one scene
track = doc.add_group_track("SYNTHS")
lead = doc.add_midi_track("LEAD", group=track)
clip = doc.add_clip(lead, [midi_note(72, 0, 2)], bars=4)

# MPE: per-note pitch bend, pressure and slide
doc.add_per_note_events(clip, note_id=1, cc=-2, events=[(0, 0), (1, 4096)])
doc.add_per_note_events(clip, note_id=1, cc=74, events=[(0, 64), (1, 0)])

doc.audit()                         # silent-damage findings, may be empty
doc.validate()                      # load-time refusals, must be empty
doc.save("new.als")
```

`LiveSet.new()` builds a minimal document with no devices, samples or preset
state. Pass `LiveSet.new(base="my-empty-set.als")` to start from your own
template instead.

Useful methods:

| Area | Methods |
| --- | --- |
| Transport | `set_tempo`, `arrange_loop`, `arrangement_loop` |
| Song | `set_scale`, `minor_version`, `schema_problem` |
| Tracks | `tracks`, `track`, `add_midi_track`, `add_audio_track`, `add_group_track`, `add_return_track`, `clone_track`, `import_track`, `remove_track` |
| Mixer | `set_track_volume`, `set_track_sends`, `set_track_enabled`, `mute_except` |
| Devices | `devices`, `add_device`, `add_master_device`, `add_device_element`, `set_param`, `get_param` |
| Clips | `add_clip`, `add_audio_clip`, `clips`, `clear_clips` |
| MPE | `add_per_note_events`, `glissando` |
| Checks | `validate`, `audit` |

## What is validated

`validate()` covers the 34 conditions that make Live refuse a document. They
fall into these groups:

- master track dialect (`MainTrack` on 12.x, `MasterTrack` on 11.x);
- global Id uniqueness, zero/missing/non-integer target Ids, `NextPointeeId`
  coverage and orphan `PointeeId` references;
- track list shape, duplicate track Ids, return-track ordering and empty groups;
- contiguous, preceding group blocks and `TrackGroupId` targets;
- session slot, freeze slot and group slot counts;
- send count against the number of return tracks;
- empty clip envelopes and the first event time;
- duplicate note Ids, dangling MPE lists, invalid CC numbers and duplicate
  note/CC pairs;
- KeyTrack Id uniqueness and KeyTrack child tags;
- duplicate Ids in every list, including rack branch members.

`audit()` covers 20 conditions Live repairs, clamps, drops or reorders without
refusing the file. Examples are group routing disagreements, clip
`Time`/`CurrentStart` mismatches, unsorted arrangement clips, notes off the
grid, out-of-range velocities and MPE values, a stale `NoteIdGenerator`, a
routing target that names no track, and a `SendsPre` list that does not match
the return count.

The full code list and the format notes behind each rule are in
[`docs/format.md`](docs/format.md).

## Limitations

- **Schema introspection needs Live installed.** Set `ABLETON_SCHEMA_DIR` to
  the directory that holds Live's `<version>.txt` schema files
  (`.../App-Resources/Schema`). Without it, the schema-aware helpers return
  empty values, the `schema_too_new` and `duplicate_compound_child` audit
  checks are skipped, and `save()` cannot refuse a document that declares a
  version newer than the installed Live. All core validation still works.
- `LiveSet.new()` produces a minimal synthetic set, not a copy of Ableton's
  factory template. For production work where Live must open the result with
  full device state, start from your own empty set with
  `LiveSet.new(base=...)`.
- Audio clip duration is read from PCM WAV files with the standard library.
  For other containers, pass `length_beats` explicitly.
- The library edits the document structure and values. It does not decode
  samples, verify audio content, or interpret third-party plugin state.
- No macOS automation, rendering or accessibility code lives here. Those are
  separate operational projects; see below.

## Companion repos

`liveset` is the pure-Python document layer. Two separate projects build on it
and stay out of this repository:

- [`ableton-render`](https://github.com/jaymeson-heller/ableton-render) is the
  macOS operational layer. It runs isolated Live worker instances, uses the
  accessibility export path, performs background renders, and handles Serum 2
  state and macro wiring. It depends on `liveset` for `.als` edits.
- [`mix-compare`](https://github.com/jaymeson-heller/mix-compare) measures a
  reference track against a render and reports the audio differences.

Neither is required to use `liveset`, and no render, macOS or Serum code is
copied here. The boundary between the projects is described in
[`docs/operations.md`](docs/operations.md).

## Non-affiliation

`liveset` is not affiliated with or endorsed by Ableton AG. "Ableton" and
"Live" are trademarks of Ableton AG. This project is an independent,
unofficial tool for working with the file format.

## Licence

MIT. See [LICENSE](LICENSE).
