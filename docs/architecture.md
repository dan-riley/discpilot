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
  integrated separately to supply catalogue data.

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

The project supports Python 3.9 or later; the Linux Conda development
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
  Properties and naming-review panel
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
        workflow.py
        state.py
    domain/
        disc.py
        analysis.py
        matching.py
        selection.py
        naming.py
        rip_plan.py
    engine/
        adapter.py
        capabilities.py
    metadata/
        models.py
        dvdcompare.py       # only if selected after evaluation
    persistence/
        settings.py
    ui/
        main_window.py
        title_tree.py
        properties_panel.py
        progress_panel.py
        dialogs.py
makemkvcon-guiserver/
    # Separate Git repository; its library module is bundled with DiscPilot.
tests/
    unit/
    integration/
    fixtures/
assets/
docs/
```

The app's engine adapter is the only layer that should know
`makemkvcon_guiserver` types. Convert those objects to app-facing models there.
Keep MakeMKV item handles inside the adapter; expose stable, typed values to
the rest of the app.
The integrated analysis subsystem consumes those normalized facts and optional
catalogue data; it should not import ShelfRip or Riplex modules.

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
- **Properties panel:** selected item's MakeMKV properties, editable fields
  supported by the engine, and a reset/revert affordance where available.
- **Naming review:** suggested name, proposed output filename, classification,
  selection recommendation, match confidence/reason, and manual override.
- **Output and actions:** destination folder, available profile controls, and
  the explicit Rip Selected action.
- **Log/progress area:** engine messages, current and overall progress, and
  cancellation.

Do not make status depend on color alone. Keep the original engine-provided
title and track facts visible when a name suggestion is present.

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
selection changes, and rip operations. Communicate with the UI using queued
signals and commands; do not call session methods from UI callbacks.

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
