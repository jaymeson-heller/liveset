# Operations: what belongs in this repo

`liveset` is deliberately narrow. It reads, edits, validates and writes `.als`
documents in pure Python, using only the standard library. It never launches
Live, never touches an audio device, and contains no macOS automation.

Two companion projects cover the operational layer:

## ableton-render

[github.com/jaymeson-heller/ableton-render](https://github.com/jaymeson-heller/ableton-render)

The macOS operational layer. It runs isolated Live worker instances, uses the
accessibility export path, performs background renders, and handles Serum 2
state and macro wiring. It depends on `liveset` for `.als` edits.

## mix-compare

[github.com/jaymeson-heller/mix-compare](https://github.com/jaymeson-heller/mix-compare)

Reference-versus-render audio metrics. It answers "does this render match the
reference?" with loudness, spectral balance, alignment and stem comparisons.

## The boundary

| Concern | Repo |
| --- | --- |
| Parse, edit, validate and write `.als` | `liveset` |
| Id namespaces, slots, routing, grid, MPE rules | `liveset` |
| CLI for validation and canonical round trips | `liveset` |
| Launching Live, accessibility export, background renders | `ableton-render` |
| Serum 2 state and macro wiring | `ableton-render` |
| Audio measurement against a reference | `mix-compare` |

Render code, accessibility code, Serum code and audio measurement code must
not be copied into `liveset`. If a change needs an `.als` mutation, it belongs
here. If it needs Live to run, it belongs in `ableton-render`.
