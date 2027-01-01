# Proposed application architecture

Status: architecture reference; implementation and guiserver behavior still
require validation.

## Product boundary

The application is a Windows-first MakeMKV frontend with a reviewable naming
workflow. It should:

- Preserve the useful expert workflow of the stock GUI: inspect a disc, browse
  titles and tracks, change selection and relevant properties, choose an output
  folder, and see messages and progress.
- Scan once, suggest names and a selection, allow review, and rip chosen titles
  in one job.
- Treat MakeMKV as an installed external engine. Do not bundle the engine or
  its proprietary assets.
- Keep `makemkvcon-guiserver` separately usable and independently versioned.
  The GUI consumes its public API; it does not duplicate its transport or
  protocol.
- Implement disc analysis, title matching and classification, selection
  recommendations, naming rules, and review as first-party GUI functionality.
- Use ShelfRip and Riplex as design references, not runtime dependencies or
  services that set titles in the GUI. A metadata library or service may be
  integrated separately to supply catalog data.

Initial non-goals:

- Reimplement MakeMKV's disc reading, decryption, or transcoding.
- Match every stock-GUI screen pixel for pixel.
- Automatically accept uncertain matches or start a rip without a reviewable
  plan.
- Support simultaneous multi-drive ripping in the first usable release.
- Promise parity for a MakeMKV setting or action until the guiserver interface
  exposes it and it has been tested against a real engine.

## Technology recommendation

The current candidate is Python with **PySide6**. The first screen is a
functional prototype using standard Qt Widgets and minimal styling.

The project supports Python 3.11 or later; the Linux Conda development
environment currently uses Python 3.12. Windows builds use a standard Python
virtual environment. Package for Windows only at first; MakeMKV remains
separately installed.

The application currently depends on `PySide6-Essentials`, not the umbrella
`PySide6` distribution that brings in additional modules such as WebEngine.
Changing dependencies does not remove packages already present in an existing
environment, so measure from a clean environment. Do not distribute the
development/build environment; the current Windows packaging workflow uses a
standard virtual environment and PyInstaller to create a one-directory
portable ZIP. Measure that artifact and validate it on Windows before treating
it as a release.

PySide6 adds a runtime dependency and licensing obligations. Review its current
distribution terms, include required notices, and verify the chosen packaging
approach before publishing.

### Alternatives considered

- **Tkinter/ttk:** simple to start and broadly available, but a less compelling
  base for the requested modern expert UI and rich title/track editing.
- **Qt Quick/QML:** supports a highly custom interface while preserving the
  Python/Qt engine integration. It needs a small design prototype and a
  deployment-size check before choosing it over Widgets.
- **.NET WPF/WinUI:** attractive if Windows-native integration is the overriding
  goal. Since the engine library and likely naming logic are Python, it adds a
  Python worker and IPC boundary; choose it only if that cost is intentional.
- **Flet:** already used by Riplex, but it is a web-style UI approach and does
  not improve the direct Python/Qt fit for this desktop-oriented title tree.

The provisional recommendation is to keep PySide6 while comparing a polished
Widgets design with QML and measuring a clean Windows package. Revisit the
framework if that evaluation shows Qt's deployment cost or UI tradeoffs do not
fit the product.

## Logical components

```text
PySide6 UI
  MainWindow
  Drive/source controls
  TitleTreeModel + title/track views
  Properties and naming review (the Name field, details pane)
  Settings, progress, log, and dialogs
          |
          v
Application workflow
  Disc/rip state machine
  Selection and naming-plan coordination
  Settings and user overrides
     |                         |
     v                         v
Engine adapter        Integrated analysis / matching / naming
  makemkvcon_guiserver.Session  ^
     |                          |
     v                          |
MakeMKV guiserver      Optional metadata-source adapter
                           e.g. DVDCompare candidate
```

Keep the initial implementation modest. The boundaries above are responsibilities,
not a requirement to create a separate package or framework for every box.

### Suggested source layout

```text
src/discpilot/
    __init__.py
    main.py
    application/
        worker.py           # QThread workers: engine calls and catalog jobs
    domain/
        disc.py
        analysis.py
        matching.py
        selection.py
        naming.py
        rip_plan.py
    engine/
        adapter.py          # EngineAdapter + ScannedTitle/ScannedTrack models
    metadata/
        models.py
        dvdcompare.py       # only if selected after evaluation
    persistence/
        settings.py
    ui/
        main_window.py      # MainWindow + title tree delegate/editors
        source_selector.py  # drive/file source picker
        icons.py      # kind icons and checkbox drawing helpers
makemkvcon-guiserver/
    # Separate Git repository (submodule); its library module is bundled.
tests/
    test_engine_adapter.py
    test_main_window_tree.py
    test_source_selector.py
    test_worker_rip_request.py
assets/
docs/
scripts/
    build_windows.ps1
    package_windows_source.py
```

The app's engine adapter is the only layer that should know
`makemkvcon_guiserver` types. Convert those objects to app-facing models there.
Keep MakeMKV item handles inside the adapter; expose stable, typed values to
the rest of the app.
The integrated analysis subsystem consumes those normalized facts and optional
catalog data; it should not import ShelfRip or Riplex modules.

**Disc identification.** The analysis subsystem identifies a disc through the
catalog's own identity fields, not disc-level engine identity: makemkvcon never
exposes the disc's AACS or DVD disc id across its IPC — the engine is prebuilt,
so exposing it would mean rebuilding makemkv-oss or calling libmmbd directly —
and TheDiscDB's `globalDiscId` covers only ~46% of sampled discs against ~92%
with the `contentHash` fingerprint we query (2026-12 sample). Identification is
therefore a funnel: content-hash fingerprint, then a title-size probe, then a
title search. A size- or title-found hit is trusted only with a pairing floor —
enough exact pairings, or one on a single-title disc — and its pairings must
carry a real share of the disc's bytes, so the clutter a studio's discs share
cannot carry a match.

**Commentary identification.** A commentary is a track of a title, never a title
of its own, and a scan rarely says which. Identification is tiered by signal
strength — the engine's own word, a feature's commentary note plus position,
catalog entries deconflicted against the page's Soundtrack(s) section, and bare
two-track shape on an extra. Entries arrive from the library per disc: an
Extras-listed commentary rides the disc that lists it; a "Commentaries:"
section's, which states no discs, rides a single-disc release's disc or stands
on the release itself. Only the ripped disc's entries apply — they pair with
its unexplained audio leftovers in track order, stereo winning, and a count
mismatch stands down. A text commentary is a subtitle track: the main feature's
last English subtitle. The identified track's Name becomes the catalog's label,
and the selection default keeps it.

**Audio track naming.** Every audio track is seeded with a descriptive default:
the codec plus the engine's channel-layout — the engine's layout words arrive
lower-case ("stereo"), the name capitalises them — and optionally a trailing
language tag. The derived name overwrites the engine's label. The formats the
codec short does not state — Atmos, DTS:X — are read from the matched release's
Soundtrack(s)
lines, which pair to the disc's tracks one to one in order: the page lists the
feature's audio in track order minus the commentaries, so same-shaped tracks
still tell apart which line is which. The description line lands on the track
that takes the descriptive label, "Descriptive Audio" by default. The
Audio tab's settings gate it — renaming and commentary renaming on
or off, the name's parts (codec, channels, language), the codec mapping, the
descriptive label, and the language tag's filter, which rides only on tracks
outside the preferred language. An identified commentary's label lands over the
derived name, and a settings change re-seeds the names on screen, sparing any
the user edited by hand.

**Matching scope.** A scanned disc is one physical disc; the page it matches to is
not — a film page lists regional releases, each holding discs, and DVDCompare
records runtimes unevenly across them. So matching combines a disc's own listing
with sibling features: a missing runtime fills from the closest sibling, a grouped
entry splits into the pieces a sibling lists separately, and a title the listing
leaves unresolved matches from a sibling feature it does not cover. How far that
combining reaches is the user's navigation, and a rip's record says which disc was
ripped, so a match that lets another disc's content stand in risks naming a title
with the wrong disc's extra. A disc pick isolates to that disc's own
listing — no fill, split, or rescue. A release pick confines combining to that
release's discs. The combined match spans the page's releases, its gaps real, but
only across siblings of the scan's own disc type: a 4K disc's extras are not the
Blu-ray's, and a scan of unknown type has no basis to filter on.

**Forced-subtitles sheet.** A community-maintained spreadsheet lists releases whose
subtitles carry forced content and what to do about each: a "Forced" row wants the
dedicated/derived forced track flagged, a "Separate" row wants its dedicated track
selected, and a "Hardcoded" row is burned into the picture and ignored. This is a
different scenario from the lone-language rule — there the whole track is the
translation and the main track takes the flag; here the sheet names a dedicated
track. It is off by default so fetching it is never a surprise: the user opts in
from the Metadata settings, and while off the sheet is neither fetched, cached nor
consulted. On, it is fetched by its CSV export (the endpoint the edit view serves
corrupts cells), cached a week like the other sources, and matched by exact
normalized title only — a containing title false-hits across sequels and
franchises — gated on the work's year, so a same-titled earlier film does not pick
up the later row's note, US rows leading. The main feature is the disc's movie and
the sheet lists releases by their movie, so the main feature is looked up under the
work's title: a page often lists no main-feature row, and the matcher's label names
the catalog's feature row while the scanned name is the disc's own wording. A
matched title wears the sheet's note on its row — the subtitles icon and the note in
the tooltip — with the no-audio warning owning the row over it and its lift
restoring the note; a sheet that cannot be fetched degrades the analysis like any
other source. A row names its track with a Track# cell, or with a description's
language ordinal when the cell carries nothing usable, and resolves against the
disc's full scan by position or ordinal in the engine's track order — the list
the MakeMKV GUI shows, so both read the disc the way its ripper saw it. A
resolved row answers the same whether it asks for Forced or Separate: its track
is selected for the rip and carries the forced flag. A row that resolves to
nothing — the Track# cells are messy and most rows name no track — keeps the
alert, the note naming the tracks resolved and flagged and the rows left to
review by hand.

## Main window and workflows

### Source and idle state

Show available drives and their state, the selected source, and available
actions. Support physical drives first. Add ISO, file, and device sources only
after their behavior is verified through the guiserver library. Expose open,
close, eject, and refresh only where the engine adapter can implement them
reliably.

### Scanned-disc state

Use a splitter layout:

- **Title tree:** titles with expandable tracks; selection checkboxes; duration,
  size, chapters, and useful track summaries.
- **Details panel:** the selected title's or track's facts as field/value
  pairs, mirroring the stock GUI's info pane (source, output filename,
  codec/channels/sample-rate/resolution/aspect/frame-rate, MKV flags,
  conversion). The tree's Source and output-filename facts live here, not in
  the tree columns. A track's MKV flags row is the one editing surface:
  Default/Forced checkboxes standing at the flags the track carries, the
  user's edits over the scan's own, the selection rules' forced and default
  flags, and the forced-subtitles sheet's forced flag on the tracks its rows resolve
  to. Edited tracks, the rules' own and the sheet's resolved tracks ride the
  rip's flag map; the rest keep the engine's flags.
- **Naming review:** the title tree's Name field is the review surface — after
  an analysis it holds the proposed name (what you see is what rips), clicking
  it still edits, and a title with named ranked match candidates gets them in
  the editor's dropdown with their runtimes. The details pane carries the
  scan's facts and the analysis verdict.
- **Output and actions:** destination folder, available profile controls, and
  the explicit Rip Selected action.
- **Log/progress area:** engine messages, current and overall progress, and
  cancellation.

Do not make status depend on color alone. A name suggestion replaces the
engine-provided name in the Name field (what you see is what rips); the
engine's own words stay visible as the row's Comment fact.

### Title tree implementation notes

The title tree is a `QTreeWidget` with one shared `QStyledItemDelegate` that
paints every row itself; the notes below are deliberate design decisions made
while matching the stock GUI's behavior.

- **No native column spans.** `setFirstColumnSpanned` makes QTreeView paint
  rows flat (dropping branch indentation), draws no branch arrows (nested
  tracks become unreachable when collapsed), and reports every click as
  column 0. Long track Names therefore paint across columns 1-4 manually:
  each of those cells draws the full Name string anchored at the band's left
  edge (the header's column-1 section position) and the view's per-cell clip
  reduces each to its slice, so the clipped slices compose into one
  uninterrupted string. Track rows' column 0 paints only the checkbox, kind
  icon, and composed label — never the Name — so it is never duplicated.
- **Hierarchy matches the stock GUI** (`uisync.cpp`): tracks nest under
  titles; derived streams (a DTS core inside a DTS-HD track, profile
  secondary streams) nest one level deeper under their parent track, with
  QTreeView's own branch arrows and indentation. Every scan starts with
  everything collapsed — titles and nested tracks alike — regardless of
  what the user had expanded before; the user expands branches manually
  (expansion is never remembered across scans, unlike the stock GUI).
- **Click-to-edit only in the Name area.** Edit triggers are off; a click
  handler hit-tests the recorded press position against the painted Name
  rect (title rows: column 0 after the checkbox and icon, ending at column
  0's right edge; track rows: the columns 1-4 band). Clicks on the checkbox,
  branch arrow, label, or other columns only select/highlight the row.
  Up/Down while an editor is open commits it and edits the next visible
  editable row. Track Names edit through a dedicated editor that writes
  column 1 directly (the framework would otherwise commit the composed
  label) and that re-applies its geometry after the view positions it, so it
  spans the full Name band instead of only column 1.
- **Custom row painting.** Row backgrounds (selection/hover/alternating/base,
  uniform across all columns), checkboxes, and kind icons are painted by the
  delegate (`ui/icons.py` holds the icon and checkbox drawing) because
  the platform style resolves different colors per cell and its checkbox
  indicator cannot be hidden for the mandatory video track's row.
- **Mandatory video track.** The main video track is always ripped; its row
  shows no checkbox and clicks where one would be are re-asserted as checked.
- **Uniform row heights and alternating stripes** follow the flat visual row
  order, so striping continues across expanded track groups instead of
  restarting when titles resume.

### Rip state

Freeze changes that would alter the active job. Show current title, per-title
and overall progress when available, messages, and a clear cancellation
confirmation. Report success, failure, or cancellation distinctly. A cancelled
or failed job may leave partial output; never present it as a complete rip.

### Settings

Separate application settings from MakeMKV engine settings. The app can own its
theme, window layout, selected metadata source, output conventions, review
behavior, and recent folders. Engine settings should be displayed or edited
only through supported engine API calls. Do not silently write MakeMKV's
settings or assume that a setting in the stock GUI is exposed through
guiserver.

The minimum title length overrides the MakeMKV setting. Other track selection settings
can use MakeMKV's or custom Discpilot settings for language, codec, channels and stream
flags. The choices apply when the disc
is scanned and again when settings are saved. A lone language takes the preferred one's
place for audio: a title whose audio is all in one language the preferred one is not
selects that language rather than leaving the rip without audio. The same stands when
the preferred language matches no track among several: the page's Soundtrack(s) order
supplies the default — the first language the page lists that the disc actually
carries, the page leading with a release's primary language. The page's ordering
arrives with the catalog match, so the fallback seeds when the analysis lands,
additively over the scan's seed. Whichever rule stands the audio in a language the
preferred one is not, the subtitles stand forced and the stand-ins stand default:
the preferred language's main subtitle tracks ride the rip carrying the forced MKV
flag so players show them over the foreign audio, and the audio the rule stands in
and the preferred language's main subtitles carry the MKV default flag so players
start the rip on the tracks DiscPilot chose. The embedded derived variants never
take either — they are usually empty, and the main track is the one that rides.
A title neither rule reaches keeps its audio unselected and its row warns, for
the user to expand and choose a language.

## Domain model and state

The app should use a small set of explicit models:

- `Drive`: engine drive index, device label, state, and disc summary if present.
- `DiscScan`: unique scan/session ID, selected source, disc label/type, and
  ordered titles.
- `Title`: scan-local key, MakeMKV title number, original name, duration,
  size, chapters, source/playlist facts, tracks, selection, and editable
  properties.
- `Track`: parent title key, track number/type, language and technical facts,
  selection, and any engine-supported properties.
- `TitleAssessment`: internal classification, selection recommendation, match
  evidence, and confidence where meaningful.
- `NameProposal`: proposed display name and filename stem, category, source
  evidence, confidence where meaningful, and explanation.
- `RipPlan`: selected title keys, final names/filenames, destination, profile
  if supported, and validation results.
- `JobState`: phase, current/total progress, messages, cancellation, and
  terminal outcome.

Use a scan-local title key such as `(scan_id, title_number)` to connect UI state
to the current engine session. Never use title number alone as a durable
cross-disc or cross-scan identity.

Model the workflow with explicit phases:

```text
idle -> scanning -> review -> ready -> ripping -> succeeded
                                      \-> failed
                                      \-> cancelled
```

Closing or replacing a disc invalidates that scan's title keys, suggestions,
and pending rip plan. Make that transition visible and require confirmation if
there are unsaved review edits.

The internal naming pipeline is described in
[naming-integration.md](naming-integration.md). Metadata integrations retrieve
facts; the GUI's own analysis and naming rules turn those facts into editable
proposals and a final rip plan.

## Threading and engine ownership

Run the UI on Qt's main thread. Run one long-lived engine worker on a dedicated
`QThread` or equivalent. The worker exclusively creates and uses the
`makemkvcon_guiserver.Session`, and serializes scan, property changes,
selection changes, and rip operations. Catalog jobs — the analysis, a re-match,
a search — run on a second dedicated thread that never touches the session, so
they go ahead beside an engine operation, a rip included. Communicate with the
UI using queued signals and commands; do not call session methods from UI
callbacks.

This ownership matters on Windows: the guiserver shared-memory handles are
placed in the parent process, and the launcher must be that parent. Keep the
engine launcher and session in the same process unless a process boundary is
designed and proven to preserve handle ownership.

Callbacks should be converted into app events and delivered between engine
calls, following `makemkvcon-guiserver`'s current callback rules. Interactive
engine questions need a deliberate request/response bridge; do not let the UI
call back into the session from an engine callback.

## Persistence and diagnostics

Persist only app-owned preferences initially, in a per-user app-data location.
Do not copy or rewrite MakeMKV configuration files. Keep logs useful for
diagnosis, but make diagnostic export opt-in and reviewable; avoid collecting
credentials, registration keys, or unrelated user files.

Every engine failure should retain its underlying error/message and be shown in
the UI. Avoid "success-shaped" fallbacks for unsupported settings, timeouts,
or incomplete output.

## Design constraints and licensing

Use stock MakeMKV source as a behavioral reference, not as code to port. The
stock GUI source has its own license terms; inspect the applicable license
before redistributing anything. `makemkvcon` and MakeMKV remain the user's own
installation. Review the `makemkvcon-guiserver` license and its MakeMKVKit
attribution requirements before publishing the GUI or bundling the library.

Original GUI project materials are licensed under MIT (see the repository
`LICENSE`). This is separate from the licenses of MakeMKV and any third-party
code, data, or assets.

PySide6 can be used for an MIT application through Qt modules available under
LGPLv3, provided the distributed application complies with the LGPL. For a
Windows release, include the required license and notices, provide the
corresponding source for the exact LGPL libraries used (including modifications,
or an accepted offer), and use a packaging approach that preserves the user's
ability to replace/relink those libraries. Audit each Qt module actually used:
some Qt functionality is GPL-only, which may require the application to use a
GPL-compatible license. Validate these obligations against the final build and
consult legal advice if uncertain. See the [Qt for Python license list](https://doc.qt.io/qtforpython-6/licenses.html)
and [Qt's LGPL obligations](https://www.qt.io/development/open-source-lgpl-obligations).
