# Engine integration and feature-parity plan

Status: working checklist. A checked API surface is not necessarily verified
against every supported MakeMKV release.

## Integration boundary

The GUI talks to a small app-owned engine adapter, which in turn calls the
public API of the separate `makemkvcon-guiserver` package. The adapter owns
conversion between engine objects/callbacks and app models. No UI module should import
protocol constants, shared-memory layouts, item handles, or transport code.

Conceptual adapter operations:

```text
discover/refresh drives
open(source, options) -> DiscScan
set_title_selection(title_key, selected)
set_track_selection(track_key, selected)
set_supported_property(item_key, property, value)
set_output_folder(folder)
save_selected(rip_plan) -> job events and result
cancel()
close/eject/backup when supported
read/write supported engine settings when supported
respond_to_engine_question(question, answer)
```

Keep this contract capability-aware. A disabled or unavailable action should
explain why; it should not quietly succeed or pretend to change engine state.

## Current surface and gaps

Based on the current `makemkvcon-guiserver` source and technical notes:

| Area | Current state | Work before claiming parity |
|---|---|---|
| Windows guiserver connection | Shared-memory transport has been exercised on Windows with MakeMKV 1.18.3. The handle ownership constraint is documented. | Re-test the packaged library and launcher behavior against the target MakeMKV versions, including 1.18.4. |
| Disc open and scan | `Session.open` supports `disc:`, `iso:`, `file:`, and `dev:` syntax. `disc:` and `iso:` are verified against MakeMKV 1.18.4 on Windows 11, including `iso:` on a machine with no optical drive. | Validate `file:` and `dev:` on real MakeMKV; expose a friendly drive/source API. |
| Titles and tracks | The session creates title and track objects from callbacks. DiscPilot's adapter normalizes each track into a `ScannedTrack` carrying the codec-short/language label (TreeInfo's shape with the Name slot emptied), a stock-GUI Type cell with flag annotations ("Audio (Core audio)", "Forced"), the `ap_iaStreamFlags` bitmask, and the details-pair list mirroring the stock info pane (channels, layout, sample rate/size, bitrate, resolution, aspect, frame rate, MKV flags, conversion). Derived streams (`FLAG_DERIVED_STREAM`, `FLAG_PROFILE_SECONDARY_STREAM`) are nested under their parent track the way `uisync.cpp` does, so the UI can show DTS cores and forced subs one level deeper. | Verify remaining track attributes and item lifetimes on real discs; keep handles private to the adapter. |
| Selection | Title and track selection state can be read/set; the UI reflects MakeMKV's scanned defaults and applies track overrides after title selection, including nested (derived) track selections. The rip plan crosses Qt threads as one Python object because typed `dict` signal arguments do not preserve mappings. | Verify changes are reflected in the stock engine's save behavior, including nested track selection, against real MakeMKV. |
| Title/track names and filename | Title `Name` and track `Name` are editable; DiscPilot explicitly sets a filename derived from an edited title name. Name edits reach the rip plan keyed by `(title, track)` and are validated against filename rules before the job starts. | Verify track-name metadata and title-name metadata on the target engine. Test punctuation, Unicode, duplicate names, Windows-reserved names, and collision behavior. Keep metadata name and output filename separate. |
| Multi-title rip | `Session.rip` selects a list of titles and saves them in one job. This is the central capability for the GUI. | Verify several real titles in one job, track selections, errors, partial outputs, and repeat scans. |
| Progress and messages | Progress and message callbacks are exposed. | Verify real callback ordering, per-title progress semantics, message formatting, and UI update frequency. |
| Cancellation | `Session.cancel()` exists and is intended to be called across threads. | Exercise cancellation during scan and save on real hardware; accurately report incomplete files. |
| Drive refresh/state | `Session.list_drives()` is implemented and the adapter normalizes it into `DiscDrive` values (number, description, state, disc type). The UI lists drives at startup, refreshes on demand, and shows the disc state. | Test public refresh, drive state, and disc-change behavior on real hardware across drives. |
| Close and eject | Close/eject commands are identified but not implemented in the session. | Implement and test before exposing the corresponding UI actions. |
| Backup | Backup command is identified but not implemented. | Implement/test separately; do not route backup through title ripping. |
| Profiles and engine settings | Profile setting is not implemented. Current session changes minimum title length only and deliberately does not save settings. | Inventory settings required by the product, expose only supported ones, and test persistence behavior before building settings UI. |
| Engine questions | The current dialog callback responds with "no answer" so the engine uses its default. | Add an explicit question/answer API and a safe GUI response bridge before relying on engine prompts. |
| Linux/macOS | Linux uses a POSIX shared-memory transport verified against the MakeMKV 1.18.3 snap (drive scan, `disc:`, `iso:`, `file:` opens); the Linux engine refuses the `std` transport. macOS still uses stdin/stdout and is untested against a real engine. A snap also needs `snap connect makemkv:removable-media` to read media mounts. | Test macOS against a real engine; keep the library boundary platform-neutral. |

The guiserver protocol is unpublished. Fake-engine tests are useful for
regressions but do not prove protocol compatibility. Keep protocol evidence,
MakeMKV version, OS, drive type, and test outcome in the test report.

## Stock-GUI behavior inventory

Use this as the parity backlog, not as a promise that every item is supported by
the current API.

### Source and disc actions

- Physical drive selection and drive/disc state.
- Open a disc and supported file-based sources.
- Close/eject source; refresh drive state.
- Disc type, label, protection/status information where provided.
- Backup-disc flow and its options.

### Title tree and properties

- Title hierarchy with tracks and chapter information. The current tree
  matches the stock GUI's nesting: tracks under titles, and derived streams
  (DTS cores, profile secondary streams, forced subs) one level deeper with
  branch arrows; every scan starts with everything collapsed.
- Select/deselect individual titles and tracks; select all/unselect all. The
  mandatory (main) video track has no checkbox and is always ripped.
- Show duration, size, source, track type/language (with stock-GUI flag
  annotations like "Core audio" and "Forced"), and a Details panel with the
  stock info pane's field/value facts for the selected row.
- Edit supported title properties, revert/reset where meaningful. Name editing
  is single-click on the Name area only (title rows: column 0; track rows:
  the columns 1-4 band); clicks elsewhere only select the row.
- Select a title profile where the engine supports it.

### Rip job

- Destination folder selection and validation.
- Save selected titles in one operation.
- Current and overall progress, status messages, and log.
- Clear cancellation confirmation and visible failed/cancelled outcome.
- Protect against accidental overwrite; report partial files after failure.

### Settings groups to evaluate

The stock GUI has general, language, I/O, DVD, protection, integration/
decryption, and advanced settings. Its advanced controls include default
selection/output naming and profile-related controls. The new GUI should create
a per-setting mapping:

```text
stock behavior -> guiserver/API support -> user value -> validation evidence
```

Keep unsupported settings out of the first settings dialog rather than
displaying controls that do not actually affect MakeMKV.

## Real-engine validation gate

Before calling the first release usable, record a repeatable Windows test run
against the exact supported MakeMKV versions:

1. Start the engine from the GUI process and confirm the session handshake.
2. Detect an empty drive, insert a disc, and confirm drive state updates.
3. Scan a physical disc once; compare title and track facts with the stock GUI.
4. Change title and track selection; rip several selected titles together.
5. Set both title metadata and output filename; verify resulting MKVs and names.
6. Exercise duplicate/invalid filenames and pre-existing output files; confirm
   no unintended overwrite.
7. Cancel a scan and a rip; verify messages, job termination, and partial-file
   reporting.
8. Trigger ordinary engine warnings/questions and confirm the user can answer
   them before proceeding.
9. Test close/eject, backup, profile, and settings only after each API operation
   is implemented.
10. Repeat on DVD, Blu-ray, and UHD Blu-ray as available; record exceptions
    rather than extrapolating from one disc.

Automated tests should cover the adapter using the fake engine, particularly
state transitions, mapping of callbacks, selection, name validation, and error
reporting. Hardware tests remain necessary for guiserver compatibility.
