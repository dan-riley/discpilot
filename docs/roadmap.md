# Implementation roadmap and decisions

Status: Phases 0–3 complete (Phase 3 closed 2026-12-20) — the program is usable
now: real discs scan, review, name and rip. The work left is one path to a single
public release: no interim release, and nothing ships until all of it is done.
Phases 0–3 remain below as history; the remaining work is grouped by theme under
"The path to the public release." Gates and groupings, not a schedule.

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

## Decisions settled along the way

Product and naming details settled as the program was built — rationale in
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

Look decisions from the UI modernization pass (2026-12-21):

- **Base style: Fusion** — Qt's own implementation rather than delegation to OS drawing assets; the
  same look on Windows 10 and 11.
- **Fixed light, palette-derived colors** — no dark theme or dark-mode setting; the app applies its
  own light palette at startup, and UI colors come from the palette rather than hardcoded values.
- **Typography** — Segoe UI at the system's point size for the app, Consolas for the log so
  MakeMKV's aligned output lines up; both chosen in the theme module beside the palette.
- **Stylesheets held back** — a partial stylesheet rule makes the style engine draw the whole element
  and lose the native states; a `QProxyStyle` is the route if rounding or padding is ever wanted.
- **Track-kind icons painted, not imported** — 16×16 marks rendered at the screen's device pixel
  ratio; the application's own title-bar, task-bar and desktop icons are a separate need (Windows
  wants a multi-resolution `.ico`).

## The path to the public release

Phases 0–3 are done and the program is usable; everything still to do is one path
to a single public release. There is no interim release — nothing ships until all
of it is done, so every item below gates that release.

The themes group the work; they are not a strict sequence, and most items are
independent of each other. A few dependencies are worth naming:

- The scraper's parser fix feeds the Easter-egg notes, commentary naming, and the
  work-level edition data the cut and play-all preferences want.
- TV episodes wait on TMDb enrichment for the episode runtimes no disc-level
  source carries.
- Catalog-source merging gets designed when the review UI exists to show its
  defaults and alternatives.
- Release and packaging comes last: its clean-system and real-disc tests run
  against the finished program.

Stock-GUI parity is whatever these themes name — the progress detail, drive
actions and source types, rich title/track properties and profiles, backup, and
engine settings — plus anything later added to them. Within a theme, the smaller
items are good entry points.

### Review UI and polish

The review screen is where every disc is inspected; these shape how it feels, reads, and behaves.

#### Modernize the UI

A general pass to bring the interface up to a current look — spacing, typography, colors, and control
styling. The items below are concrete pieces of it; this is the umbrella. The settled look decisions
are listed under "Decisions settled along the way."

**Scope:** widget-level appearance — colors, typography, spacing, control styling. No layout or
information-architecture changes; a look pass, not a redesign.

**Order:** colors and typography first. They decide how every later item reads — the keep/review colors,
dimming non-matched titles and the details pane all sit on one palette. The theme's behavior items are
independent of the base look.

#### Telling keep from review in the check state

A title arrives checked when a named catalog match or the classifier's keep stands behind it, but
the checkbox is binary: a named-match review title arrives checked beside a keep. The fix is to
color-code them in the tree — keep and review in distinct colors — so they can be told apart at a
glance; the Recommendation stays visible in the details pane meanwhile.

**Done 2026-12-22** — the whole row carries the verdict's color: keep green, review amber, stronger when checked and a lighter wash when unchecked. Review titles now arrive unchecked, waiting on the user's own decision.

#### Progress bar: consistent height

The progress bar's height is inconsistent — sometimes a full bar, sometimes a thin line. Render it at
one consistent height.

**Done 2026-12-21**

#### Progress bar: read speed, ETA, and per-track progress

Surface stock-MakeMKV-style progress detail: read speed, estimated time to finish, and progress for
both the individual track and the whole rip. Stock-GUI behavior — parity work, so like everything
else on this path it is release-essential.

**Done 2027-01-01** — two stock-style bars (current title, whole rip) with elapsed/remaining
labels; the engine's info rows fold into compact lines — read rate on the status line, the
source/output file and size pairs under the current bar, the source disc and free space under the
total bar.

#### Dim non-matched titles

Dim titles that matched no catalog entry, so matched and unmatched read apart at a glance in the tree.

**Done 2026-12-22** — the dim covers everything the catalog named nothing: no match, and a match that names no title. A name the user types lifts it.

#### Navigate the UI while ripping

Keep the interface navigable during a rip — browsing titles and the details pane should not be
blocked while a job runs.

**Done 2026-12-23** — unlocked applicable controls and added a second thread to allow loading other matches.

#### Expand a title's second level on expand

Expanding a title should also expand its second level — the tracks and derived streams (DTS cores,
forced subtitles) one level deeper — so they show without a second click.

**Done 2026-12-22**

#### Name field: replace vs append on click

Decide the Name field's click behavior: select the whole value so a keystroke replaces it, or place
the caret to append. Open question — pick one and make it consistent.

**Done 2026-12-22** — a click selects the whole value, so a keystroke replaces it.

#### Bigger "Rip Selected" button

Make the primary "Rip Selected" action more prominent; it is the commit action and should read as one.

**Done 2026-12-21**

#### Details pane: drop alternating row colors

Reconsider alternating row colors in the details pane; a flat background may read cleaner. Open
question.

**Done 2026-12-21**

#### Details pane: no box within a box

The details pane was a box within a box — a group box wrapped around the framed tree. Drop the outer
box and let the tree fill the pane.

**Done 2026-12-21**

#### Details pane: show and edit the classification

Surface each title's classification — feature, trailer, behind-the-scenes, and so on — in the details
pane, and allow editing it, so the review shows what each title is and a wrong classification can be
corrected.

**Done 2026-12-22** — the pane shows the classification with a combo to correct it, and the
correction re-renders the folder, suffix and prefix.

#### Details pane: edit the output filename

Let the output filename be edited directly in the details pane, distinct from the title's Name
(metadata). The Name field is today's review surface; a direct filename edit lets the user set the
exact file to be written.

**Done 2026-12-22** — the pane's Proposed filename row carries a field; an edit stands over the
proposal and the rip writes the file exactly as typed.

#### Remembering the window size

The window should come back the size the user left it, not the build's default: save the size (and
position) with the other settings on close and restore it at startup. Until then the window opens at
its default size and content is capped or wraps — combos, the status line and the title tree — so
nothing expands it on its own between launches.

**Done 2027-01-01** — the window's layout rides the settings file: close saves its geometry and
the tree/details split, startup restores both. Nothing saved, no geometry any more, or a position
landing on no screen (a monitor unplugged since) falls back to the default size, centered on the
primary screen; the settings dialog carries a Reset window size button for the same recovery by
hand.

### Naming, grouping, and selection

The smaller naming and path fixes, plus the grouping and preference work that shapes how titles are
named and selected.

#### Audio track auto-renaming

Give audio tracks descriptive default names from their codec and format — DTS-HD MA, TrueHD Atmos,
and the like — rather than bare codec labels, so the tree and the output read clearly.

**Done 2026-12-26**

#### Consistent slashes in paths

Normalize path separators so output paths use one consistent slash style across platforms, with no
mixed `/` and `\`.

**Done 2027-01-01** — the output folder joins the platform's own separator style at every entry —
the field, the saved settings and the settings preview — so typed, saved and ripped paths never
mix `/` and `\`; runs collapse and trailing separators drop.

#### Fix concatenated release titles

A release/disc title can come back with its edition run into the studio with no separator — a Street
Fighter release reads "Blu-ray ALL America - Universal PicturesExtreme Edition" instead of "…Universal
Pictures - Extreme Edition" — when the release carries an edition with a special title. Split the release
title so the studio and edition parts are cleanly separated. This is a disc-title/edition concern
rather than the movie's cut edition, though the two can be related.

**2026-12-23**: not fixed DiscPilot-side — the defect is the parser's, recorded as the fourth gap under "The scraper's parser gaps"; release names stay concatenated until the fork or upstream PR lands. A same-day seam-split heuristic was removed in its favor.

**2026-12-24**: implemented in the fork — the header is read node-by-node, studio and edition joined with " - " — and verified against six real pages (42 names separated, control unchanged). DiscPilot is wired to the fork submodule with a cache-shape bump; the upstream PR is pending.

#### Special characters in DVDCompare names

Handle special characters and punctuation in catalog-supplied (DVDCompare) names cleanly, so they
neither break filenames nor read awkwardly. Builds on the punctuation cleaning already in the search
paths.

A 2026-12-23 rip located the corruption at its source: DVDCompare pages declare iso-8859-1 but carry
UTF-8 replacement-character bytes (EF BF BD) where apostrophes and dashes belonged, rendering as
"ï¿½" once decoded — the original characters are unrecoverable. A cleanup heuristic is viable and the
rip's manual corrections validate it: a replacement between letters becomes an apostrophe (confirmed
correct); one between words becomes a dash — the original character is unknown (hyphen, en dash, or
em dash), and the hyphen is the safe filename choice.

**Done 2026-12-23** — every catalog text field is repaired on the way in and again from cache: an apostrophe between letters, a hyphen between words — the validated pair — plus, from the same data, a space at a word edge and nothing flush against punctuation or a string edge.

#### Smart grouping

Grouping today follows the page's own headings: a feature listed under a heading — timed or
play-all included — is named after it ("Heading - feature"), and trailers take the "Trailers - "
prefix (2026-12-19, `auto-naming-plan.md` step 12). The next step is analyzing the names
themselves to create groups the page does not carry — clustering the leftovers by what they are
called, or promoting a recurring authoring-name prefix into a group — so a disc whose page lists
nothing under headings still files its extras the way the user shelves them. Design it against the
decision log's records: the proposals against the user's final names are exactly the material that
shows which groups a real library wants.

A 2026-12-23 combo rip is concrete material: the group prefixes added by hand there are exactly
what the parser fix would produce, and its trailers kept bare names because the heading gap blocked
the TRAILERS classification the "Trailers - " prefix needs.

#### Cut and play-all preferences

Selection preferences the review UI does not yet carry. Which to auto-select between a play-all and
its individual pieces — the leaning default is the play-all when it runs under ~10-15 minutes and the
parts above that, disc-dependent, which is why it is a setting. Which cut to prefer: theatrical,
extended, director's, or all — DiscPilot should not silently drop a cut the user wants. The
work-level edition, which `WorkInfo.edition` does not carry yet: release selection ranks editions by
their listings' runtimes rather than by name, and the sources to investigate are TheDiscDB's item
data, TMDb, and dvdcompare-scraper — the last's parser fix landed 2026-12-24, so release-header
editions and `Notes:` lines now enter the model (the parser-gaps entry below). Surfacing the
play-all ↔ piece linkage through the segment map belongs here too. The behavior is already honest —
play-alls and competing cuts stay in review, never dropped — so this is preference polish, not
correctness (decision 2026-12-20).

A 2026-12-23 rip refined when a play-all deserves review: only when the segment titles it contains
are themselves named or matched. Play-alls that matched a page listing by runtime and got named,
while their segments matched nothing, arrived in review and should have been kept; a play-all whose
segments all matched correctly stayed review — and stays review once grouped naming names the
group, because its pieces are all there. The structural path also drops the "the catalog matched
it to …" evidence line a named match would carry.

**2026-12-26**: the preference side is built. The settings dialog's new Selection tab carries the
cut preference (all cuts / theatrical / extended / director's, default all), the play-all mode
(Automatic by length — the default / play-all and parts / play-all only / parts only) and the
short-play-all threshold (default 15 minutes, used by Automatic only). In Automatic, a play-all
whose parts are bare — named by neither disc nor catalog — is selected at any length; with named
parts, at or below the threshold the play-all is selected and its parts left
unselected, above it the named parts are selected and the play-all waits. The cut preference moves
crowned cuts whose matched label names another cut to review and leaves a label
naming no cut alone. What remains of the item is the work-level edition.

#### Default selection and output-name templates

The parity work's convenience items: what the review selects by default when it
opens, and output-name templates — the Jellyfin, Kodi, and Plex presets plus a
custom template from the settled naming decisions — so a rip lands named the way
the user's media library expects. Default selection builds on the cut and
play-all preferences above.

**Done 2027-01-01** — the templates stood with the naming work: the three server presets carry the
per-install knobs and the live preview, free-form custom templates staying deferred to the TV work
(2026-12-18). The default selection is now a setting: the Selection tab's "Select on open" chooses
what arrives checked when the analysis lands — keeps only (the standing behavior), keeps plus the
review titles the catalog named, every title, or none.

### Engine, settings, and maintenance

The engine-capability parity work — drive actions, source types, rich properties
and profiles, backup, engine settings — plus how DiscPilot's settings relate to
MakeMKV's, and the housekeeping around them. For each engine feature, first prove
the library API and real-engine behavior, then implement its UI, preserving an
explicit unsupported state for features the engine does not expose; the theme is
done when every item below is built with its controls tested.

#### Drive actions and source types

Drive actions — eject and close — and scanning from sources beyond the physical
disc: file and ISO. The product-decisions table still weighs whether file/ISO
sources are MVP or later; this item is where that question lands.

#### Rich title/track properties and profile support

Surface the engine's richer title and track properties in the review, and support
MakeMKV profiles, so the review can show what the stock GUI shows and profile
track choices can be honored.

#### Backup workflow

The stock GUI's backup mode — make a decrypted copy of the disc rather than
select titles — as a second mode alongside ripping.

#### Engine settings and settings persistence

Which engine settings DiscPilot exposes, and how its own settings persist between
sessions. The foundation the override and custom-settings items below build on.

#### Overriding MakeMKV settings

DiscPilot settings options that override MakeMKV's own settings for the session — passed where the
engine supports a per-session setting, never written to the user's `settings.conf`. The first knob is
the scan's minimum title length: the adapter opens the session without `min_length`
(`engine/adapter.py`), inheriting the user's `dvd_MinimumTitleLength` — the 30s default hides real
titles (2026-12-14 Windows pass; 20s revealed them), and guiserver's `Session.open` already carries a
per-session floor that is never saved. The other direction is on record too: raising the floor skips a
title that makes engine 1.18.4 loop. Pairs with the engine-settings item above. (Decision 2026-12-20.)

Deferred here from the audio-naming work (2026-12-26), each an engine session override:
- Core-audio selection preference: select all core audio, no core audio, or only required core
  audio. Which cores are required is codec-pair dependent — a DD core under TrueHD is required
  (players without TrueHD support cannot extract it), a DTS core under DTS-HD MA is not (players
  decode it directly).
- Language selection for the session: select only the preferred language or all languages.
- Select a lone non-preferred language anyway: when a disc carries exactly one language and it is
  not the preferred one, select it anyway — no such engine setting exists today.
- Forced subtitles: when that lone-language selection applies, set the forced flag on the
  subtitles.

  2026-12-26: implemented minimum time override and custom track selection which can
  override the default MakeMKV settings.

  2026-12-31: implemented — when the lone-language rule fires, the preferred
  language's main subtitle tracks ride the rip carrying the forced flag.

  2026-12-31: implemented — the page-ordered audio fallback: when the preferred
  language matches no audio track among several, the first language the release's
  Soundtrack(s) section lists that the disc carries stands in for it, seeded when
  the analysis lands; the forced flag follows the same rule, the fallback's
  selected audio and subtitle tracks also stand default, and a title neither
  rule reaches keeps its audio unselected with a warning on its row.

#### Fully custom settings instead of inheriting from MakeMKV

The broader direction behind the per-session overrides above: give DiscPilot its own settings model
rather than inheriting MakeMKV's. Decide how much DiscPilot should own versus mirror, and keep the
user's `settings.conf` untouched. Pairs with the override item and the engine-settings item above.

#### Routine cache clearing

A way to clear the catalog cache the matching relies on — the DVDCompare and TheDiscDB lookups — on
demand or on a schedule, so a stale cache does not keep returning old matches.

**Done 2027-01-01** — the Metadata tab carries a "Clear catalog cache" button: it drops every
cached entry — DVDCompare, TheDiscDB and the sheet alike — and the log reports how many stood.
The schedule side already stood: each entry's TTL expires it on read.

### Matching, catalog, and sources

The larger matching and catalog features: disc and set identity, how sources are combined, and the
scraper/parser decisions underneath.

#### Isolating a set to one disc

A 2026-12-20 rip log from a two-disc set's film disc shows the leak: several titles matched from disc
2's material — the sibling cross-fill pairs titles against sibling discs' features ("8 title(s)
matched from sibling discs of the page — features the chosen disc does not list"), and grouped
features split in from other releases of the film. The rescue is deliberate, since a disc's own
listing can omit features it really carries, but it lets one disc's content stand in for another's,
and every such match is a chance to name a title with the wrong disc's extra.

The decision: once a disc is placed in a set, confine matching to that disc's own catalog entries in
both sources — DVDCompare's release/disc listing and TheDiscDB's pairing — so a disc's rows only ever
answer for that disc. Whether the sibling rescue survives in demoted form (cross-disc matches marked
as such and ranked below the disc's own) or is dropped for isolation is the question to settle
against the decision log: its records show which cross-disc matches a rip actually kept.

A 2026-12-23 combo rip shows the mirror case: the 4K page's disc entry carried the Blu-ray's listing
inline as merged text, which dropped the image counters the Blu-ray's own page carries — storyboard
and gallery titles surfaced from the merge but could not pair by chapter count. Pointer resolution
follows only placeholder discs, so an entry carrying both a pointer and its own merged listing never
reaches the disc's authoritative page.

2026-12-25: implemented. The review UI's Movie row now navigates page → release → disc: the disc
combo names the release's discs and stands at the disc the analysis paired against, and picking one
pins page, release, and disc to re-match isolated to that disc's own listing — no sibling fill,
split, or rescue. A release pick confines combining to that release's discs; the combined match
spans the page's releases but only siblings of the scan's own disc type, a 4K scan filling from 4K
discs alone. The demote-or-drop question settled as both: navigation isolates, and combining keeps
the rescue confined and type-filtered. TheDiscDB needed no change — a pinned page's result stands
alone without the precision layer, and the combined match's precision identifies the disc itself.
What remains is the mirror case above: pointer resolution for an entry carrying both a pointer and
its own merged listing.

#### Linking a disc across sessions

Deferred from `auto-naming-plan.md` step 8 (decision 2026-12-20), the plan's last unbuilt step. A
combo pack is usually two physical discs, so the Blu-ray is often ripped in a later session, and
nothing ties it to the 4K work except DiscPilot recognizing the link — spotting an existing rip of the
same film in the output folder, or keeping a local record of discs already processed — and matching
the new disc to the same film page and release. Automatic where the evidence is clear, with the user
always able to switch format or release by hand. The deferral rests on the search paths built
2026-12-19/20 — the TheDiscDB title search, the tail drop, manual search, punctuation cleaning — which
already let a combo's second disc find the same film page from its own label; what remains is the tie
that saves the user a manual search on discs whose labels differ.

A 2026-12-23 combo rip is the scenario in miniature: the Blu-ray was ripped in a later session and
its main feature deliberately unchecked, the 4K session having already ripped the film. A link that
recognized the existing rip could pre-uncheck the main feature with an evidence note — today the rip
record shows the uncheck with no way to tell intent from accident.

#### Fingerprinting ISO images

The content-hash fingerprint walks an on-disk folder layout, so it cannot fingerprint an un-ripped
`.iso` directly — there is no filesystem to traverse. MakeMKV reads ISOs natively, so scanning and
matching are unaffected; only TheDiscDB's exact-identity path loses ISO discs. The lookups' fallbacks
cover them meanwhile: the title-size probe, and the title-search path built 2026-12-20. Fingerprinting
an ISO would mean mounting or parsing the image — deferred from the naming plan at close (2026-12-20).

#### Choosing and merging catalog sources

Once more than one catalog can answer (DVDCompare, TheDiscDB, TMDb), how they are combined becomes a
user-facing decision:

- An option to enable/disable each source, all on by default.
- An option to pin which source carries a match — e.g. prefer a particular DVDCompare disc
  type/release, or TheDiscDB when it has a fingerprint match.
- A merged mode that queries all enabled sources and, per title, defaults to the answer the sources
  agree on most (a majority), while still surfacing the alternatives so the user can override. The
  review UI is where the default and the alternatives are shown.

How this should look in the UI is still open; design it when the review UI is built.

#### The community forced-subtitles sheet

The sheet lists releases whose subtitles carry forced content and what to do — "Forced" rows want the
dedicated/derived forced track flagged, "Separate" rows want its dedicated track selected,
"Hardcoded" rows burned in and ignored; distinct from the lone-language override above (there the
whole track is the translation and the main track takes the flag; here the sheet names a dedicated
track); lookups match exact normalized titles gated on the work's year; what remains is the
track-touching half — identifying which subtitle track a row means (Track# cells messy, most rows
name no track) and setting the flag/selection it asks for.

  2026-12-31: implemented Phase A — the fetch, cache, exact-title match with its year gate, and the
  title-row alert (subtitles icon and the sheet's note in the tooltip; the no-audio warning owns the
  row over it, and its lift restores the note).

**Done 2026-12-31** — the track-touching half: a row's Track# (or its description, when the cell
carries nothing usable) resolves against the disc's full scan by position or language ordinal;
resolved tracks are checked and carry the forced flag into the rip; rows that resolve to nothing keep
the alert, the note naming what stands and what to review by hand.

#### Matching disc comment names

Disc-authored names often carry tokens that clue which catalog label they are: an authored segment
name and the label it matches share distinctive words. Extras pair by runtime today; a token-overlap
signal between the disc's comment names and the page's labels would confirm runtime guesses or
create matches runtime alone cannot make — most valuable where a page lists no runtime for a piece
at all (2026-12-23 rip).

**Done 2027-01-01** — both halves stand: a name pass pairs page features with neither runtime nor
image count to titles on their label's token overlap — TheDiscDB precision rows' descriptions among
the names — and corroboration where runtime is ambiguous: when an assigned title sits between free
features, a unique overlap of at least two content words with no rival singles out the selection
instead of the review wait.

#### TMDb enrichment

Canonical title, year, overview and the tmdb/imdb/tvdb ids for naming tags. Needs a user-supplied key
— the settings dialog's Metadata tab already carries the field — and the app must be fully usable
without one. DVDCompare and TheDiscDB cover the everyday needs; TMDb is enrichment, which is why it
stayed unbuilt through the naming plan.

#### TV episodes

The naming work is movies-first; TV episodes are second (the plan's scope decision). When it starts:
episode classification and naming, the custom template, and the `episode_code_style` already carried
on the style record but unused — plus episode runtimes from TMDb for discs no disc-level source knows.

#### Surfacing Easter-egg notes

Easter eggs are content DiscPilot keeps, but DVDCompare pages usually bury them in an `Easter eggs:`
/ `Notes:` section (gaps surveyed in `auto-naming-plan.md`; the fork parses every labeled section
since 2026-12-24 — the parser-gaps entry below), and whether TheDiscDB labels them is unknown.
Carrying the sections through the catalog adapter is done (2026-12-24, same entry); what remains is
deciding what review and naming do with them. Until then the clutter regex must not guess at
easter-egg names, and easter-egg titles reach DiscPilot only through whatever a match does name.

#### The scraper's parser gaps

Four confirmed gaps in `dvdcompare-scraper`'s parser. Two have honest interim behavior on record
(decision 2026-12-14 in `auto-naming-plan.md`). Only the "Extras:" section enters the model, so a
commentary sitting solely in the standalone `Commentaries:` section is lost — commentary naming waits
on this. And a multi-runtime entry ("(2:43 + 18:15)") parses to no runtime, leaving its part titles
unmatched — the fix should expose a parts list, not a sum or a first-part pick. The fix is additive:
parse every labeled section and expose the `+`-joined runtimes as parts.

2026-12-24: gaps one and two implemented in the fork — every labeled section enters the model
(`Commentaries:` as its own feature list, the rest as raw text keyed by label), and a `+`-joined
runtime entry exposes its parts with `runtime_seconds` left `None`. Verified against a
pre-change baseline over six real pages. DiscPilot is wired with a cache-shape bump, and the
commentary naming and part-title matching the gaps waited on are built.

The third is heading detection. The parser calls a line a group heading only when it ends with ":" or carries
"Play All" wording and a runtime inside the same parenthesis. Headings in other forms — a plain "Production",
or "Deleted Scenes (with Play All function) (4:17)" with the wording and runtime split across parentheses —
parse as ordinary features, and the page's dash-nested items flatten beside them: no parent title reaches naming,
so the heading grouping never fires for that disc, and the cross-fill even reads the flattened
"Production" heading as a runtime-less feature, splitting a sibling disc's piece in its place. A
page whose headings end with colons  groups fine, which made the gap look
disc-dependent. The interim behavior is honest — flat names, nothing mis-named. The parser-side fix
is structural, not heuristic: the page marks every piece with a "- " dash prefix and the parser
already reads those dashes — it only drops them when no heading was recognized to nest under, so
believing them restores the tree with no content guesswork. The same signal never reaches
DiscPilot, so DiscPilot-side grouping can only infer headings from titles and runtimes, where menus,
unnamed features, and image-only pieces share the heading's shape.

A 2026-12-23 page confirmed the gap on a real disc, and the group prefixes a real rip added by
hand are the grouping believing the dashes would have produced. 2026-12-24: implemented in the
fork — nesting is depth-aware (a dash run's length is the piece's depth; a piece parents under the
nearest shallower one), so headings of any shape become parents and depth jumps nest correctly.
Verified against real pages including the 2026-12-23 disc and another page whose depths jump
1→4→8. DiscPilot is wired to the fork submodule with a cache-shape bump (v3) so stale flat trees are
discarded; commentary and Easter-egg surfacing wait on gaps one and two.

The fourth is the release header. The parser flattens the whole `<h3>` with `get_text(strip=True)`, which strips
the space between the studio name and the `<br>`-delimited edition, then removes the year span by string replacement,
so the two run together — "…Universal Pictures" plus "[2009 Release]" plus "Extreme Edition" comes out "…Universal
PicturesExtreme Edition". Every boundary is in the DOM — studio text, year span, `<i>` edition — so the fix is
structural: read the nodes apart and join the segments with " - "; it also covers the uppercase-run seams
("VCLPlatinum") that no text heuristic can split safely. A 2026-12-23 rip found it; 2026-12-24:
implemented in the fork and verified against six real pages, DiscPilot wired to the fork submodule —
upstream PR pending.

The Easter-egg notes item above is the same decision — patch, fork, or upstream PR, eventually.

### Release and packaging

The last theme — it gates on everything above, because its tests run against the
finished program. From the old Phase 5 (release hardening):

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
