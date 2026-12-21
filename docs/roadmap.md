# Implementation roadmap and decisions

Status: Phases 0–3 complete (Phase 3 closed 2026-12-20) — the program is usable now:
real discs scan, review, name and rip. Phases 4–5 are the release track. This is a set
of gates, not a schedule.

## Recommended initial product decisions

| Topic | Starting recommendation | Still to decide |
|---|---|---|
| Platform | Windows 10/11 first | Whether another platform is a near-term requirement |
| UI | Python + PySide6; current prototype uses Qt Widgets | Compare a designed Widgets/QML prototype and a clean Windows package before committing to the UI approach |
| Engine | External MakeMKV install; separate `makemkvcon-guiserver` package | Decided 2026-12-20 — focused on 1.18.4 until the v2.0/2.1 issues resolve; newer versions expected to work |
| Scan/rip behavior | One scan, user review, selected titles saved together | Whether file/ISO sources are MVP or later |
| Naming | First-party analysis, matching, selection, and naming rules | Decided 2026-12-13 — DVDCompare + TheDiscDB sources, Jellyfin/Kodi/Plex + custom conventions; see `docs/auto-naming-plan.md` |
| Multi-drive | One active disc/session in the first release | Whether queued multi-drive support is a launch requirement |
| Product name | DiscPilot | Check name/trademark availability before public release; do not imply MakeMKV endorsement |
| Project license | MIT for original GUI and `makemkvcon-guiserver` code | Confirm third-party notices and obligations for each release |

These are defaults to keep design moving, not commitments made on the user's
behalf.

## Immediate follow-ups from the first Windows test — all done

These were observed issues to fix before calling multi-title ripping and Windows
launch ready; all three confirmed (2026-12-20):

1. **Unique, editable output names.** Multiple scanned titles can have the same
   default output filename, so the engine rejects a multi-title rip. Add
   per-title filename review/editing or unique proposals, and validate
   collisions before starting the job. Verify that at least two selected
   titles produce distinct files in one rip. **Done 2026-12-18** — proposals
   dedupe by title number within a folder, the Name field is the review
   surface, and the rip files under the wired names
   (`docs/auto-naming-plan.md` step 12).
2. **Windowed Windows launch.** The portable build now uses PyInstaller's
   windowed mode and launches directly through `DiscPilot.exe`. Verify on
   Windows that no console remains open and that startup failures are
   diagnosable. **Done** — confirmed working 2026-12-20.
3. **Measure the portable release.** Do not package the development or Conda
   environment as the application. Build the Windows ZIP from the declared
   environment, measure its size, and test extraction and launch on a clean
   Windows system. Portable builds keep their data — settings and the catalog
   cache — in `data/` next to the executable, so the folder is the whole app.
   **Done** — confirmed working 2026-12-20.

## Phase 0: confirm scope and technical feasibility

**Complete** — the capability table and real-engine verification live in
`docs/engine-integration.md`; item 4's catalog decision resolved 2026-12-13.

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

**Complete** — the engine operations are the bundled `makemkvcon-guiserver`
submodule's public API; `docs/engine-integration.md` records what is verified.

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

**Complete** — real discs scan, review and rip end to end; Phase 3's naming work
builds on this slice.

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

**Complete 2026-12-20** — `docs/auto-naming-plan.md` is closed; its Closure section
records the evidence, the settled questions, and where the deferred scope went.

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

## Open decisions for the release track

The program is usable now — Phases 0–3 are complete: real discs scan, review,
name and rip. Phases 4 and 5 are the release track, and one decision still
shapes both:

- Which exact stock-GUI controls are essential for the first release? Phase 4's
  parity checklist starts here; the naming workflow is in, the rest is open.

Resolved since this list was written — naming details and rationale in
`docs/auto-naming-plan.md` (closed 2026-12-20):

- **Naming results that matter most:** movies first, TV episodes second.
- **Output conventions:** presets for Jellyfin, Kodi, Plex plus a custom template;
  Jellyfin/Kodi are the primary targets.
- **External catalog:** required — DVDCompare via `dvdcompare-scraper` (decision
  2026-12-13), with TheDiscDB as an opportunistic precision layer and TMDb optional
  later.
- **Review-before-rip:** propose, never auto-apply; no automatic ripping until the
  matching source, confidence policy, and failure/recovery behavior have been
  validated.
- **Install shape:** the zip-based portable build only — no full exe installer
  (decision 2026-12-20); the portable build is measured and clean-system tested.
- **MakeMKV versions:** focused on 1.18.4 until the v2.0/2.1 issues are resolved,
  expecting newer versions to work anyway (decision 2026-12-20).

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
- Run the naming pipeline against a real older DVD — the VIDEO_TS fingerprint path is
  synthetic-tested only — and against a disc TheDiscDB does not know by content, to
  exercise the title-search path.
- Publish a compatibility statement based on the real-engine test matrix.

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

## Future scope: linking a disc across sessions

Deferred from `auto-naming-plan.md` step 8 (decision 2026-12-20), the plan's last
unbuilt step. A combo pack is usually two physical discs, so the Blu-ray is often ripped
in a later session, and nothing ties it to the 4K work except DiscPilot recognizing the
link — spotting an existing rip of the same film in the output folder, or keeping a local
record of discs already processed — and matching the new disc to the same film page and
release. Automatic where the evidence is clear, with the user always able to switch
format or release by hand. The deferral rests on the search paths built 2026-12-19/20 —
the TheDiscDB title search, the tail drop, manual search, punctuation cleaning — which
already let a combo's second disc find the same film page from its own label; what remains
is the tie that saves the user a manual search on discs whose labels differ.

## Future scope: fingerprinting ISO images

The content-hash fingerprint walks an on-disk folder layout, so it cannot fingerprint an
un-ripped `.iso` directly — there is no filesystem to traverse. MakeMKV reads ISOs
natively, so scanning and matching are unaffected; only TheDiscDB's exact-identity path
loses ISO discs. The lookups' fallbacks cover them meanwhile: the title-size probe, and
the title-search path built 2026-12-20. Fingerprinting an ISO would mean mounting or
parsing the image — deferred from the naming plan at close (2026-12-20).

## Future scope: overriding MakeMKV settings

DiscPilot settings options that override MakeMKV's own settings for the session — passed
where the engine supports a per-session setting, never written to the user's
`settings.conf`. The first knob is the scan's minimum title length: the adapter opens the
session without `min_length` (`engine/adapter.py`), inheriting the user's
`dvd_MinimumTitleLength` — the 30s default hides real titles (2026-12-14 Windows pass;
20s revealed them), and guiserver's `Session.open` already carries a per-session floor
that is never saved. The other direction is on record too: raising the floor skips a title
that makes engine 1.18.4 loop. Pairs with Phase 4's engine-settings item. (Decision
2026-12-20.)

## Future scope: cut and play-all preferences

Selection preferences the review UI does not yet carry. Which to auto-select between a
play-all and its individual pieces — the leaning default is the play-all when it runs under
~10-15 minutes and the parts above that, disc-dependent, which is why it is a setting.
Which cut to prefer: theatrical, extended, director's, or all — DiscPilot should not
silently drop a cut the user wants. The work-level edition, which `WorkInfo.edition` does
not carry yet: release selection ranks editions by their listings' runtimes rather than by
name, and the sources to investigate are TheDiscDB's item data, TMDb, and
dvdcompare-scraper — the last likely needing the parser fix above, since release-header and
`Notes:` lines do not enter the model today. Surfacing the play-all ↔ piece linkage through
the segment map belongs here too. The behavior is already honest — play-alls and competing
cuts stay in review, never dropped — so this is preference polish, not correctness
(decision 2026-12-20).

## Future scope: TV episodes

The naming work is movies-first; TV episodes are second (the plan's scope decision). When
it starts: episode classification and naming, the custom template, and the
`episode_code_style` already carried on the style record but unused — plus episode runtimes
from TMDb for discs no disc-level source knows.

## Future scope: TMDb enrichment

Canonical title, year, overview and the tmdb/imdb/tvdb ids for naming tags. Needs a
user-supplied key — the settings dialog's Metadata tab already carries the field — and the
app must be fully usable without one. DVDCompare and TheDiscDB cover the everyday needs;
TMDb is enrichment, which is why it stayed unbuilt through the naming plan.

## Future scope: the scraper's parser gaps

Two confirmed gaps in `dvdcompare-scraper`'s parser, both with honest interim behavior on
record (decision 2026-12-14 in `auto-naming-plan.md`). Only the "Extras:" section enters
the model, so a commentary sitting solely in the standalone `Commentaries:` section is
lost — commentary naming waits on this. And a multi-runtime entry ("(2:43 + 18:15)")
parses to no runtime, leaving its part titles unmatched — the fix should expose a parts
list, not a sum or a first-part pick. The fix is additive: parse every labeled section and
expose the `+`-joined runtimes as parts. The Easter-egg notes item above is the same
decision — patch, fork, or upstream PR, eventually.

## Future scope: telling keep from review in the check state

The analysis sets each row's check state to its recommendation, but the checkbox is binary:
keep and review titles both arrive checked. Telling them apart in the tree is future UI
polish; the Recommendation stays visible in the details pane meanwhile.
