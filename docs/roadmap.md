# Implementation roadmap and decisions

Status: proposed sequence. This is a set of gates, not a schedule.

## Recommended initial product decisions

| Topic | Starting recommendation | Still to decide |
|---|---|---|
| Platform | Windows 10/11 first | Whether another platform is a near-term requirement |
| UI | Python + PySide6; current prototype uses Qt Widgets | Compare a designed Widgets/QML prototype and a clean Windows package before committing to the UI approach |
| Engine | External MakeMKV install; separate `makemkvcon-guiserver` package | Exact MakeMKV versions to support |
| Scan/rip behavior | One scan, user review, selected titles saved together | Whether file/ISO sources are MVP or later |
| Naming | First-party analysis, matching, selection, and naming rules | Decided 2026-12-13 — DVDCompare + TheDiscDB sources, Jellyfin/Kodi/Plex + custom conventions; see `docs/auto-naming-plan.md` |
| Multi-drive | One active disc/session in the first release | Whether queued multi-drive support is a launch requirement |
| Product name | DiscPilot | Check name/trademark availability before public release; do not imply MakeMKV endorsement |
| Project license | MIT for original GUI and `makemkvcon-guiserver` code | Confirm third-party notices and obligations for each release |

These are defaults to keep design moving, not commitments made on the user's
behalf.

## Immediate follow-ups from the first Windows test

These are observed issues to fix before calling multi-title ripping and Windows
launch ready:

1. **Unique, editable output names.** Multiple scanned titles can have the same
   default output filename, so the engine rejects a multi-title rip. Add
   per-title filename review/editing or unique proposals, and validate
   collisions before starting the job. Verify that at least two selected
   titles produce distinct files in one rip.
2. **Windowed Windows launch.** The portable build now uses PyInstaller's
   windowed mode and launches directly through `DiscPilot.exe`. Verify on
   Windows that no console remains open and that startup failures are
   diagnosable.
3. **Measure the portable release.** Do not package the development or Conda
   environment as the application. Build the Windows ZIP from the declared
   environment, measure its size, and test extraction and launch on a clean
   Windows system. Portable builds keep their data — settings and the catalog
   cache — in `data/` next to the executable, so the folder is the whole app.

## Phase 0: confirm scope and technical feasibility

1. Agree on the initial platform, supported MakeMKV version range, and essential
   stock-GUI features.
2. Verify the guiserver workflow against real Windows MakeMKV 1.18.4. Include
   the currently tested 1.18.3 only if it is intended to remain supported.
3. Make an evidence-backed capability table from stock behavior to
   `makemkvcon-guiserver` API to real-engine test.
4. Specify the integrated naming workflow and decide which external catalog
   source, if any, is needed. Evaluate its API, data coverage, dependencies, and
   license obligations separately from the GUI's own naming logic.
5. Compare a visually designed Qt Widgets screen with a Qt Quick/QML prototype,
   measure a clean Windows package, and confirm the Qt modules and LGPL/GPL
   obligations for the intended distribution.

**Exit:** no critical MVP operation depends solely on a fake-engine test or an
assumption about the unpublished protocol.

## Phase 1: harden the reusable engine API

Do not grow the GUI around private protocol details. Add only the
`makemkvcon-guiserver` public operations needed by the agreed MVP, with focused
fake-engine tests and real-engine checks:

- Stable public drive discovery/refresh and disc-state reporting.
- A clear scan result containing the fields the app's internal analysis and
  naming logic need.
- Title/track selection and name/filename edits with read-back verification.
- Reliable job, progress, cancellation, and partial-output results.
- A supported way to surface and answer engine questions.
- Close/eject or backup only if included in MVP scope.

Keep the package cross-platform in design, but do not claim cross-platform
real-engine validation until it has been run.

**Exit:** the GUI can perform its agreed engine operations without reaching
into session internals or silently accepting default answers.

## Phase 2: usable end-to-end vertical slice

Implement the minimum complete flow:

1. Locate and launch the installed MakeMKV engine.
2. Select a physical drive and scan once.
3. Display titles and tracks with selection controls and useful facts.
4. Choose and validate an output folder.
5. Rip multiple selected titles in one engine job.
6. Show messages/progress, allow cancellation, and report success or failure.

The initial UI slice includes a collapsed-by-default title tree matching the
stock GUI's nesting (tracks under titles; derived streams such as DTS cores and
forced subtitles one level deeper; every scan starts with everything collapsed),
default track selections, individual track selection, a Details panel with the
stock info pane's fields, and single-click Name editing on title and track
rows. Name edits reach the rip plan per title and per track; title-name edits
are sent as metadata and as an explicit derived output filename. Validated this
works, but need to add an auto-incrementing filename if we don't set the title.
Stock MakeMKV appends the title number, ie MyMovie.mkv, MyMovie_t03.mkv,
MyMovie_t10.mkv.

Use the fake engine for automated workflow/UI tests and a real disc for the
Windows acceptance run.

**Exit:** one real disc can be scanned once, reviewed, and have multiple chosen
titles ripped together without restarting the scan.

## Phase 3: integrated disc analysis and naming

Implementation detail lives in `docs/auto-naming-plan.md`; its catalog decision is
resolved (2026-12-13): DVDCompare via `dvdcompare-scraper` is required, TheDiscDB is an
opportunistic precision layer, TMDb stays optional.

1. Implement the GUI's own normalized disc/title models, analysis, matching,
   classification, selection recommendations, and naming rules.
2. Add an optional metadata-source integration if the desired workflows need
   catalog data. Evaluate the `dvdcompare-scraper` library used by Riplex as
   one candidate; do not depend on Riplex itself.
3. Show original name, proposed name and filename, classification,
   recommendation, and match evidence before ripping.
4. Allow edits and selection changes independently.
5. Validate complete output paths, case-insensitive collisions, invalid names,
   and existing files.

**Exit:** an uncertain match or unavailable data source cannot silently produce
a misleading accepted name or selection; manual naming remains usable without
external catalog access.

## Phase 4: expert feature parity

Prioritize by importance and engine support:

1. Drive actions and source types.
2. Rich title/track properties and profile support.
3. Backup workflow.
4. Engine settings and settings persistence.
5. Advanced conveniences such as default selection and output-name templates.

For each feature, first prove the library API and real-engine behavior, then
implement its UI. Preserve an explicit unsupported state for features the
engine does not expose.

**Exit:** the agreed parity checklist is complete, with every exposed control
tested and documented.

## Phase 5: release hardening

- Package and install on clean Windows 10/11 systems with MakeMKV installed
  separately.
- Verify engine discovery, paths with spaces/Unicode, upgrades, and user-data
  persistence.
- Include required third-party notices and license information.
- Test logs and crash reports for accidental inclusion of credentials or
  unrelated personal data.
- Publish a compatibility statement based on the real-engine test matrix.

## Decisions to revisit before implementation

- Which exact stock-GUI controls are essential for the first release?
- Which MakeMKV versions and media/source types will be supported initially?
- Is an installer/portable build expected for the first public release?

Resolved since this list was written (details and rationale in
`docs/auto-naming-plan.md`):

- **Naming results that matter most:** movies first, TV episodes second.
- **Output conventions:** presets for Jellyfin, Kodi, Plex plus a custom template;
  Jellyfin/Kodi are the primary targets.
- **External catalog:** required — DVDCompare via `dvdcompare-scraper` (decision
  2026-12-13), with TheDiscDB as an opportunistic precision layer and TMDb optional
  later.
- **Review-before-rip:** propose, never auto-apply; no automatic ripping until the
  matching source, confidence policy, and failure/recovery behavior have been
  validated.

## Future scope: choosing and merging catalog sources

Once more than one catalog can answer (DVDCompare, TheDiscDB, TMDb), how they are combined
becomes a user-facing decision:

- An option to enable/disable each source, all on by default.
- An option to pin which source carries a match — e.g. prefer a particular DVDCompare
  disc type/release, or TheDiscDB when it has a fingerprint match.
- A merged mode that queries all enabled sources and, per title, defaults to the answer
  the sources agree on most (a majority), while still surfacing the alternatives so the
  user can override. The review UI is where the default and the alternatives are shown.

How this should look in the UI is still open; design it when the review UI is built.

## Future scope: surfacing Easter-egg notes

Easter eggs are content DiscPilot keeps, but DVDCompare pages usually bury them in an
`Easter eggs:` / `Notes:` section the scraper does not parse (gaps surveyed in
`auto-naming-plan.md`), and whether TheDiscDB labels them is unknown. Surfacing them likely
means patching or forking `dvdcompare-scraper` — a parser decision rather than a
classification rule; until then the clutter regex must not guess at easter-egg names, and
easter-egg titles reach DiscPilot only through whatever a match does name.

## Future scope: remembering the window size

The window should come back the size the user left it, not the build's default: save the
size (and position) with the other settings on close and restore it at startup. Until then
the window opens at its default size and content is capped or wraps — combos, the status
line and the title tree — so nothing expands it on its own between launches.

## Future scope: smart grouping

Grouping today follows the page's own headings: a feature listed under a runtime-less
heading is named after it ("Heading - feature"), and trailers take the "Trailers - "
prefix (2026-12-19, `auto-naming-plan.md` step 12). The next step is analyzing the names
themselves to create groups the page does not carry — clustering the leftovers by what
they are called, or promoting a recurring authoring-name prefix into a group — so a disc
whose page lists nothing under headings still files its extras the way the user shelves
them. Design it against the decision log's records: the proposals against the user's
final names are exactly the material that shows which groups a real library wants.

## Future scope: isolating a set to one disc

A 2026-12-20 rip log from a two-disc set's film disc shows the leak: several titles
matched from disc 2's material — the sibling cross-fill pairs titles against sibling
discs' features ("8 title(s) matched from sibling discs of the page — features the
chosen disc does not list"), and grouped features split in from other releases of the
film. The rescue is deliberate, since a disc's own listing can omit features it really
carries, but it lets one disc's content stand in for another's, and every such match is
a chance to name a title with the wrong disc's extra.

The decision: once a disc is placed in a set, confine matching to that disc's own
catalog entries in both sources — DVDCompare's release/disc listing and TheDiscDB's
pairing — so a disc's rows only ever answer for that disc. Whether the sibling rescue
survives in demoted form (cross-disc matches marked as such and ranked below the disc's
own) or is dropped for isolation is the question to settle against the decision log:
its records show which cross-disc matches a rip actually kept.
