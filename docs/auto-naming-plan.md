# Auto-naming implementation plan

Status: **closed 2026-12-20** — this plan for `docs/roadmap.md` Phase 3, detailing the
pipeline in `docs/naming-integration.md`, is complete for its movie-first scope and stands
as a record of the decisions, not a live plan; future scope lives in `docs/roadmap.md` and
this document is not updated further. ShelfRip and Riplex are design references only, never
runtime dependencies. As of 2026-12-16 the comparable-facts layer (Approach 1), the
main-feature classifier, the DVDCompare catalog layer, the disc fingerprint +
TheDiscDB catalog layer, the naming rules with the three layout presets, the matching
funnel (step 7), the precision and sibling cross-fill halves of matching (step 8:
TheDiscDB pairings outrank the runtime pairing where they hit; a disc's missing
feature runtimes fill from the page's sibling discs, a grouped entry splits into
the pieces a sibling lists separately, and a title the release's listing leaves
unresolved draws from sibling features), candidate ranking by relevance with the
cross-page fallback (step 7's ranking replaced and step 8's fallback, both after the
Street Fighter ISO misidentification), classification v2 (step 9: the duplicate,
play-all and clutter rules plus the match-consuming half), and the pipeline wiring
(step 10a: `analysis.py` runs the whole chain in one call and the worker's `analyze()`
slot emits one `DiscAnalysis` after every scan) are built; the licensing
question that gated the catalog is resolved — DiscPilot depends on `dvdcompare-scraper`
as a runtime dependency (decision 2026-12-13, see the evaluation below), and read-only
surfacing of the analysis in the details pane (step 10b), and the headless review state
(step 11a: `review.py`'s `ReviewSession` records accept/edit/keep-original and
resolve-or-leave-unknown decisions per title, scoped to one scan) and review in the Name field
(step 11b: the field holds the proposal — what you see is what rips — with ranked match
candidates in the editor's dropdown; a panel first built the same day was replaced by it after
the Windows pass), and the settings dialog (step 12: Metadata / Naming / Output tabs over a
persisted `settings.json`, with the naming style wired into the pipeline and the rip gate),
followed by the step 12 follow-up that puts the proposals where they belong: the rip now files
under the analysis's library folder with the proposed stems, one engine job per destination
folder — and the 2026-12-18 simplification that makes collision handling one behavior: dedupe
by title number, and overwrite existing files after one confirmation. The naming
customization knobs on the three presets (2026-12-18, step 12's entry) are built end to end —
the headless knobs and the settings-dialog controls with the live preview — followed by the
movie/release selection on the Movie row and the analysis progress reporting (both 2026-12-19,
step 12's entries): the user can correct a wrong page or release pick and re-match against it,
and the catalog phase after a scan reports its stage instead of sitting still. The decision log
(2026-12-19, step 13's entry) appends one JSON record per rip — the pipeline's proposals against
the user's final selects, the re-match pick and the Movie-field override included — beside
`settings.json`, the comparison material the algorithm refinement reads; the same pass fixed the
rip dropping a label-less main-feature edit its re-render used to reset. The first wide test's
three fixes followed (2026-12-19, steps 7, 8 and 12's entries): storyboards and galleries pair
by chapter count to the image-only listings that carry none, a feature under a page heading is
named after it with a "Trailers - " prefix for trailers behind a grouping setting, and a
TheDiscDB row that names no title no longer displaces the name DVDCompare gave a title; the
second and third rounds followed the same day (step 13's entries) — a feature two titles
dispute goes to the stronger claim, a title the dispute releases falls back to its chapter
count and selects the image-only feature no other title holds, and a page feature that names
a different piece than the selected evidence types nothing; the fourth round the same day
closes the wide test's swapped pair — two titles whose chapter counts tie on two image-only
features exchange their placements when the neighboring titles' groups flow the other way. Of
step 8 only cross-session linking was not built, deferred to the roadmap at close
(2026-12-20); the Closure section below records where everything went.

## Closure (2026-12-20)

The plan is complete for its movie-first scope: every step is built, the suite is green
(633 tests, mypy clean), and the verification items are closed — the per-chunk Windows
checkpoints all passed through 2026-12-20 (including the wide test's four fix rounds and
the 2026-12-20 batch), the offline check passed 2026-12-20 (no network, cold cache: the
scan completes, original names stand, lookup failures report clearly, and the rip works),
and the decision log is the coverage measurement — records accumulate per rip and drive
refinement.

Deferred to `docs/roadmap.md` at close (decision 2026-12-20): cross-session linking
(step 8's last unbuilt piece), the scan-floor question (step 1 — as part of the broader
MakeMKV-settings override), the cut/play-all preference knobs and the edition fill
(step 4), TV work, TMDb enrichment, the scraper's parser gaps, ISO fingerprinting, and
telling keep from review in the check state.

Settled since the plan's open questions: classification precedence — the 2026-12-20
MainMovie work settled it, a precision pairing classifying the title and identification
standing against the structural rules and the placement flag alike.

Refinement candidates on record, driven by the decision log rather than scheduled: attr 49
as classification evidence (waiting for more examples), the remaining catalog expectations
(which features a disc should carry; competing-cut selection), and the provisional clutter
string set (it held up through the wide test).

## Context

The DiscPilot UI is in good shape: it scans a source, shows the stock-GUI title tree,
edits names, and rips selected titles. What it cannot do is say *what* it is looking
at. Every title still carries MakeMKV's raw name, the user has to know which title is
the movie, and nothing suggests an output filename or layout.

`docs/naming-integration.md` and `docs/roadmap.md` (Phase 3) already specify the shape
of the work: *normalize facts → optional catalog lookup → match → classify → name →
review → rip plan*, with ShelfRip and Riplex as design references only, never runtime
dependencies. This plan fills that in.

Decisions:

| Topic | Decision |
|---|---|
| Scope | **Movies first**, TV episodes second |
| Automation | **Propose, never auto-apply** — *revised 2026-12-16*: the proposal stands in the row's Name field and *what you see is what rips*; reviewing means editing the field, with no separate accept step (step 11b) |
| Review defaults | The recommendation arrives as the row's check state — keep and review check, skip unchecks (2026-12-16) |
| Layout | Presets for **Jellyfin, Kodi, Plex** plus a **custom template**; Jellyfin/Kodi primary — the custom template is deferred to the TV work (2026-12-17) — *revised 2026-12-18*: customization for movies is parameterized knobs layered on the selected preset, not a fourth style; free-form templates stay deferred to the TV work (see the step 12 entry) |
| Collisions | **One behavior, no setting** (2026-12-18, replacing the 2026-12-17 warn mode): dedupe filenames within a folder by appending the MakeMKV title number (the engine's `_t07` convention); confirm once before overwriting existing files, with the count and up to five filenames |
| Catalog | **DVDCompare is required** — the most comprehensive source, and the hardest to use |
| Code layout | Not bound to the `domain/` structure in `docs/architecture.md` — see below |

## What the two reference apps actually do

The two references were read in full. They disagree about the right source, and the
disagreement is informative:

| | ShelfRip | Riplex |
|---|---|---|
| Primary disc source | **TheDiscDB** — free, keyless GraphQL | **TMDb** (needs user key), then **DVDCompare** |
| Disc identity | Content-hash **fingerprint** → the exact disc | Title string + format + year |
| Per-title identity | **Yes** — `sourceFile`, `segmentMap`, `itemType`, `season`, `episode`, `description` | No — runtime heuristics |
| DVDCompare | Optional, **off by default**, extras naming only | Primary catalog, via `dvdcompare-scraper` |
| HTTP stack | stdlib `urllib`, sync | `httpx` + `asyncio` |

The two sources are strong in opposite ways, which is why the answer is *both*:

- **DVDCompare is comprehensive but imprecise.** It covers far more discs, and lists
  every release's extras with runtimes. But it does not map content to actual title
  files on the disc, so matching falls back to runtime comparison. Riplex's own issue
  tracker says so directly — `riplex/issues/thediscdb-metadata-source.md`: DVDCompare
  "does NOT map them to actual title files on the disc", extras "frequently all
  collapse into `Featurettes/`", and "matching relies on runtime heuristics, which is
  fragile when several features run within seconds of each other."
- **TheDiscDB is precise but thin.** When it has a disc, the match is exact per title
  (`ShelfRip/discdb.py:37-52`). When it doesn't, it has nothing. Its data is also open
  on GitHub (`TheDiscDb/data`), consumable without scraping.

So: **DVDCompare drives the lookup; TheDiscDB is an opportunistic precision upgrade**
that, when it hits, replaces runtime guessing with exact identity. Neither alone is
enough — which is the same conclusion both projects reached from opposite directions.

## Evaluating `dvdcompare-scraper`

The evaluation below is from reading the v0.1.20 source, not its metadata. The library
is small and self-contained: ~900 lines of source (`models.py` 74, `scraper.py` 427,
`parser.py` 561, `cli.py` 138) with ~1,400 lines of tests.

**What it genuinely solves** — the parts that are annoying to rewrite:

- `parser.py` handles dvdcompare.net's real-world HTML messiness: charset detection,
  disc-range expansion, bonus-feature link sentinels, pointer extraction. It has 896
  lines of parser tests behind it.
- Transport resilience: browser-like headers, referer chains, a persistent cookie jar,
  HTTPS→HTTP fallback for official hosts only (never on 403/429), and a 2–3s
  human-like pause between requests (`scraper.py:225`).
- **Box-set pointer resolution** (`scraper.py:317-410`, ~90 lines) — follows
  placeholder discs like "DISCS ONE - FOUR: Season 1" to the film page that actually
  holds the discs, renumbers them, trims to the placeholder range, and guards against
  cycles. This is real domain logic we would otherwise reimplement.
- Clean data model: `FilmComparison → Release → Disc → Feature`, with `runtime_seconds`,
  `feature_type`, `is_play_all`, and `pointer_fid` on features.
- `DVDCOMPARE_BASE_URL` env override, which makes it testable without network.

**The problems:**

1. **It has no license.** No `LICENSE` file in the sdist, no `license` field in
   `pyproject.toml`, nothing in the README, and PyPI metadata returns empty (re-checked
   2026-12-11: still 0.1.20, still unlicensed). Under default copyright, shipping it in
   a distributed app is not permitted. **This is the one real blocker**, and it is cheap
   to resolve.
2. **Everything is `async`.** DiscPilot's worker is synchronous Qt/QThread. Workable —
   call `asyncio.run()` per lookup inside the worker thread, no event loop in the Qt
   app — but it is a wrinkle, not a clean fit.
3. **`requires-python >=3.11`** against DiscPilot's `>=3.9`. The code uses
   `from __future__ import annotations` throughout, so 3.9 probably works, but that is
   untested and unofficial.
4. Two new runtime deps: `httpx` and `beautifulsoup4`.

**Recommendation: use the library, but resolve the license first.** The parser and
box-set logic are the expensive parts to own, and a same-author MIT precedent makes the
ask easy:

1. **Ask AnyCredit5518 to add a license** (MIT, matching Riplex — same author, and
   Riplex already depends on this package). This is likely a formality and is the first
   action, before any code is written.
2. If a license lands, **depend on `dvdcompare-scraper`** and decide separately whether
   to raise DiscPilot's Python floor to 3.11 (cleanest) or keep 3.9 and verify the
   library works there.
3. If no license, **do not copy or vendor the code** — write a first-party client
   instead, accepting that we own dvdcompare.net's HTML quirks. ShelfRip's
   `extras.py:122-303` is a working stdlib-only reference for this path.

Either way the *integration* shape is the same, so the later steps can proceed against
a thin internal interface (`catalog/dvdcompare.py`) that hides which option won. The
evaluation is a gate on that one module, not on the rest of the work.

**Resolution (2026-12-13): use the library.** Use is permitted — the
author has not published a license, but the README's usage guidance ("Please use
responsibly and respect their servers") and the package's role as the client powering
Riplex's disc lookup make the intent clear. Nothing here is easier or better done
first-party: the parser's HTML-quirk handling and the box-set pointer logic are
exactly the parts not to own. The remaining wrinkles are handled in
`catalog/dvdcompare.py`: the async API is bridged with a per-lookup `asyncio.run()`
on the calling (worker) thread, and DiscPilot's Python floor is raised to 3.11 (the
Windows build already requires 3.12). The library's `find_film` ranking is deliberately
not used — choosing between candidate film pages stays a DiscPilot decision the review
UI sees. The dependency and its license status are recorded in `THIRD_PARTY_NOTICES.md`.

## Code layout

The `domain/` package structure sketched in `docs/architecture.md:116-121` is
deliberately not followed here. DiscPilot's models are small and mostly serve one
caller each; a package per concern would be more ceremony than the code deserves. The
layout is flatter:

```
src/discpilot/
    analysis.py        # the whole pipeline in one call + DiscAnalysis  [BUILT]
    discinfo.py        # normalize MakeMKV scan output into comparable facts  [BUILT]
    fingerprint.py     # TheDiscDB content hash  [BUILT]
    catalog/
        base.py        # the internal interface everything codes against  [BUILT]
        dvdcompare.py  # dvdcompare-scraper adapter (decision 2026-12-13)  [BUILT]
        thediscdb.py   # GraphQL client  [BUILT]
        tmdb.py        # optional enrichment
        cache.py       # shared TTL cache  [BUILT]
    matcher.py         # match a scanned disc to a catalog release + features
    classify.py        # title classification + selection recommendations  [BUILT]
    naming.py          # name proposals + layout presets  [BUILT, proposals only]
    review.py          # assessment/proposal state shared with the UI
```

## Approach

### 1. Comparable facts (`discinfo.py`) — built

`ScannedTitle` / `ScannedTrack` in `engine/adapter.py` currently keep `duration`,
`size` and `chapters` as **formatted strings** (`"1:23:45"`, `"4.2 GB"`), which cannot
be compared or hashed. Add parsed numeric counterparts alongside them, keeping the
engine strings for diagnostics per `naming-integration.md:82-83`.

Model shape follows `naming-integration.md:59-82`: `DiscFacts{scan_id, source_kind,
disc_label, disc_type, titles[]}`; `TitleFacts{scan_local_key, make_mkv_number,
original_name, duration_seconds, size_bytes, chapter_count, source_file, playlist,
segment_map, video facts, audio_tracks[], subtitle_tracks[]}`; structured `TrackFacts`
(number, kind, language, codec, channels, commentary). Carry `playlist`/`segment_map`
even when sparsely populated — TheDiscDB pairs on `sourceFile`/`segmentMap`, and they
are the difference between exact identity and runtime guessing.

Implemented 2026-12-12 with two naming decisions: `playlist` is `ap_iaSourceFileName`,
the same attribute the adapter already carries as `source_file` (Riplex calls it the
playlist), so `TitleFacts` keeps one field for it rather than two holding one value;
and "video facts" is a small `VideoFacts{codec, resolution, aspect_ratio, frame_rate}`,
with `TitleFacts.video` None when the title has no video track.

Also parse the disc volume label into a title candidate. ShelfRip's `label_key()`
(`discdb.py:225-234`) is a good reference: upper-case, split on `_-.`, strip
`D/DISC/DISK/DVD/VOL/CD <n>`, and strip a trailing bare disc number *unless* the match
is a film — so `THE_SANTA_CLAUSE_2` is not mistaken for disc 2 of `THE_SANTA_CLAUSE`.
Implemented already as `label_key()` in `discinfo.py`.

**Scan completeness depends on MakeMKV's minimum-length setting.** The adapter opens
the session without `min_length` (`engine/adapter.py:398`), so a scan inherits the
user's `dvd_MinimumTitleLength` — 30 seconds by default in `settings.conf`. Windows
testing 2026-12-14 confirmed the default hides real titles: dropping it to 20 seconds
revealed the Blu-ray's missing short titles. guiserver already supports a per-session
floor — `Session.open(source, min_length)` sends `SetSettingInt`, and session settings
"last only for this session and are never saved" (`session.py:157`) — so DiscPilot can
request a lower floor without touching the user's MakeMKV configuration. Open question:
what floor DiscPilot should ask for (and whether it is a setting of its own); decides
with the step-10a wiring or sooner as a small adapter change. Note the other direction
already on record: raising the floor skips a title that makes engine 1.18.4 loop.

### 2. Catalog layer (`catalog/`)

All network access lives here, behind one interface, so the DVDCompare decision stays
local. Every source returns structured results and explicit errors; none of them mutate
MakeMKV state or make the final selection (`naming-integration.md:86-89`).

**DVDCompare** (primary): search by title, fetch the film comparison, and expose
releases → discs → features with `runtime_seconds` and `feature_type`. Rate-limit to
respect dvdcompare.net (the library already pauses 2–3s; `THIRD_PARTY_NOTICES.md:176`
notes the 3s rule).

**Known gaps in the `dvdcompare-scraper` parser — surveyed 2026-12-14** over the raw
HTML of the three Vanilla Sky film pages (fids 2318, 31379, 64947) plus the Blade
Runner (43651), Apocalypse Now (51435) and LOTR (55880) 4K pages, as this section
asked. Two parser gaps, both confirmed against real pages:

1. *Only the "Extras:" section enters the model.* `parse_film_page` parses the first
   section whose label contains "Extras:" and stops; the other labeled sections have
   no fields in the model at all. The survey enumerated what a release actually
   carries: `Commentaries:`, `Extras:`, `Subtitles:`, `Aspect Ratio:`, `Picture
   Format:`, `TV System:`, `Soundtrack(s):`, `Case type:`, `Notes:`, `Easter eggs:`,
   `HDR:` (4K pages), plus release-header and credit lines. Commentary often survives because
   contributors also list it inside Extras — verified, fid 64947's commentary is a
   parsed feature — and is lost only when it sits solely in the standalone
   `Commentaries:` section — verified, fid 2318 and fid 31379's America release. A
   MakeMKV scan never names a commentary track, so naming commentaries needs that
   section parsed; commentary naming stays a priority.
2. *Multi-runtime entries defeat the runtime regex.* `parse_feature_line` matches a
   single `(M:SS)` / `(H:MM:SS)` / `(NNN mins)`; the real entry "Photo Gallery with
   Audio Introduction ... (2:43 + 18:15)" parses to `runtime_seconds=None` with the
   runtimes stuck in the title text, while the disc carries the two parts as separate
   titles. The fix should expose a parts list, not a sum or a first-part pick.

**What the catalog can and cannot pair** (survey, with same-day corrections): a
commentary is **an audio track of the main feature's title, not a separate disc
title**, and its entries carry no runtimes — there is no title to pair, and
identifying the track is best-effort: the engine's commentary flag and any
descriptive track name are often absent, and without either a commentary is
indistinguishable from an ordinary audio track. The catalog section's value is the
label to name the track with when identification succeeds. The main feature's
runtime is **contributor-dependent**, not universally absent: the LOTR page lists
"The Film - Theatrical Version" (2:58:25) and both Extended parts with times, while
the three Vanilla Sky pages and the Blade Runner and Apocalypse Now pages carry
`* The Film` / "The Film (...)" entries with no times. When a page lists times,
runtime pairing can carry the main feature; when it does not, nothing from DVDCompare
can — and TheDiscDB (step 8) closes that gap only for the fraction of discs it knows,
so duration-based classification remains the everyday fallback.

**Decision 2026-12-14: a fork or upstream PR, eventually — not now.** DiscPilot
proceeds in the meantime with each gap's honest interim behaviour: the main feature
pairs by runtime only when the page happens to list it (duration-based classification
carries it otherwise, and TheDiscDB upgrades only discs it knows); commentary, being
an audio track rather than a title, never enters title pairing (identification stays
best-effort on engine flags and track names, and the naming label waits for the
scraper fix); and a multi-runtime entry leaves its part titles unmatched. When the
fix is picked up it is additive — parse every labeled section (commentaries as their
own list, the spec sections kept as raw text), and expose `+`-joined runtimes as a
parts list — not a second parser bolted onto the library, which would mean running
two scrapers and keeping them in sync.

**TheDiscDB** (opportunistic precision): fingerprint lookup, then a title-size fallback.
Two lookup paths mirroring `ShelfRip/discdb.py:165-212`:

- Fingerprint — query on `contentHash`, confirmed by comparing each returned disc's
  hash back to ours.
- Title sizes — the top two titles over 50 MB by byte size. DiscPilot **already has
  these** from the scan, so this works even when the disc cannot be read. Require ≥2
  exact size hits (or exactly 1 title on the disc) before trusting it, as
  `discdb.py:194-196` does.

Pair our titles to theirs (`discdb.py:137-162`): **exact byte size first**, then
duration within ±1s plus matching `sourceFile` or `segmentMap`.

**TMDb** (optional): canonical title, year, overview, and the `tmdb`/`imdb`/`tvdb` ids
(for naming tags), plus episode runtimes for TV when no disc-level source knows the
disc. Needs a user-supplied key in settings, and **the app must be fully usable without
one.** ShelfRip marks its key `required: True` (`app.py:1068`) — DiscPilot should not.

**Fingerprint** (`fingerprint.py`), ported from `ShelfRip/discdb.py:82-111`:

- Blu-ray/4K: `BDMV/STREAM/*.m2ts`, sorted by name.
- DVD: `VIDEO_TS` `.ifo`/`.bup`/`.vob` (case-insensitive), sorted by name.
- MD5 over each file's size as an 8-byte **little-endian** integer.
- DVDs also keep a `legacy_hash` over *all* files in `VIDEO_TS` when it differs, and
  lookups try the new hash first (`ShelfRip/docs/dvd-fingerprints.md`).

This reads **file metadata only** — sizes are unaffected by AACS encryption, so an
encrypted disc still fingerprints. Verify on Windows that the optical drive is readable
as a filesystem for `disc:` sources. Where it is not, fall through to the size lookup
rather than failing.

**Limitation: ISO images.** The fingerprint walks an on-disk folder layout, so it cannot
fingerprint an un-ripped `.iso` directly — there is no filesystem to traverse. This does
not affect the rest of the pipeline: MakeMKV reads ISOs natively (`iso:` is verified, see
`engine-integration.md`), so scanning and matching are unaffected; only the content-hash
path needs a folder layout or a mounted image. Fingerprinting an ISO would mean mounting
or parsing the image, deferred for now.

**Cache** (`cache.py`): SHA1-keyed JSON in the app-data cache dir. Riplex's TTLs are a
sensible starting point — 7 days for TMDb, 30 for DVDCompare — with namespace-version
invalidation so a parser change does not serve stale parses.

### 3. Matching and release selection

*Scheduled as steps 7–8 in Order of work; this section is the design they implement.*

The catalog turns a scanned disc into a confirmed match. It is a funnel, and each step
narrows the field before the next:

1. **Candidate film pages.** Searching the disc's title returns film pages with title,
   year, and format. This is where "American Pie" disambiguates — the 1999 original and
   its sequels are separate pages, told apart by year.
2. **Format picks the page.** 4K and Blu-ray versions of the same film are often separate
   film pages (the Oppenheimer search returned fid 66397 for 4K and 66398 for Blu-ray), so
   4K vs. Blu-ray can mean a different page, not just a different release. The scan already
   knows the disc's format (UHD/BD/DVD), so candidates can be filtered before asking anyone.
3. **Release within the page.** A film page lists regional releases, each with discs and
   features. Choosing the exact release is its own step: the user's pick wins, else the page's
   American releases — every release when none carries the region — ranked by the pairing they
   place (the most titles at the closest runtimes, ties in page order), and a preview of each
   release's disc/feature list lets the user override. The sibling rescue fills a release's
   missing runtimes from the page, so what separates releases in that ranking is their own
   listing — the edition's cut (2026-12-19).
4. **Match.** Scanned titles then pair to the chosen release's features by runtime, which is
   what classification and the review UI consume. An image-only listing — a storyboard, a
   gallery — carries no runtime, only an image count in its feature_type text ("(16 images)");
   the count is parsed into `Feature.image_count` and stands in for the runtime: a title the
   runtime left unassigned pairs to it by chapter count, exact counts first and a few off
   tolerated under the same ambiguity rules (2026-12-19). A title the runtime placed also sees
   the image-only features its chapter count fits among its candidates — an exact runtime
   pairing can be a coincidence the chapter count exposes — the selection standing (2026-12-19).
   A title a feature dispute released falls back to the same chapter count and selects the
   image-only feature no other title holds (2026-12-19). Two chapter-placed titles that tie at
   the same chapter fit exchange placements when the neighboring titles' groups flow the other
   way (2026-12-19).

**Combo discs, and combining data across siblings.** A 4K release often bundles a Blu-ray
disc. When we meet that Blu-ray disc — which may carry the same features, or be all special
features — we still want the 4K page and the Blu-ray disc *under that release*, not
necessarily the standalone Blu-ray page; that targeting, and the cross-session link below,
are the combo-specific parts and remain to be built. The data combining around them is
not combo-specific: any page records runtimes unevenly — one disc may list a feature's
time and a sibling not, or two regional releases may share the same extras with times on
one and not the other. So matching should treat the targeted release/page as
authoritative and cross-fill only missing fields (a null runtime, say) from the closest
sibling, flagging rather than silently merging where siblings disagree. The targeted listing
can also be *thinner* than the scan: when it holds nothing a scanned title can pair to, or
everything close is already held by another title, a sibling disc's feature the listing does
not cover by name is the next place to look — closest-first, one feature to one title, and
every pairing citing the disc and release it came from. All of this resolves
from data the scraper already returns — no scraper change needed.

**Across sessions.** Wanting the 4K page only helps if DiscPilot is actually on it. A
combo pack is usually two physical discs, so the Blu-ray is often ripped in a later
session, and then nothing ties it to the 4K work except DiscPilot recognizing the link —
spotting an existing rip of the same film (the 4K) in the output folder, or keeping a local
record of discs already processed — and matching the new disc to the same film page and
release. This should happen automatically where the evidence is clear, and the user must
always be able to switch format or release by hand.

### 4. Classification (`classify.py`)

Categories: main feature, alternate cut, episode, extra, duplicate, clutter. Both
references converge on concrete thresholds worth reusing:

- Duplicate: same resolution, duration within **5s**, identical byte size
  (`riplex/src/riplex/disc/analysis.py:1114`).
- Very short / logo-warning-menu: under **45s** (ShelfRip's `skip_extras_under_seconds`,
  `identify.py:85`) or **120s** (Riplex) — built with 45s on 2026-12-15: the only number
  tied to what people actually skip; Riplex's 120s labels but never skips.
- Play All: duration ≈ sum of the kept pieces. ShelfRip skips it when its pieces are
  kept separately and sum to **≥70%** of it (`identify.py:1543-1545`).
- Clutter regex (`identify.py:1477`): `menu|copyright|fbi|piracy|warning|credits|
  easter egg|digital copy|sneak peek|previews|promo|logo|screensaver`. Built 2026-12-15
  without `easter egg`: easter eggs are content DiscPilot keeps — they usually sit in a
  DVDCompare `Easter eggs:`/`Notes:` section the parser does not surface (known gaps above),
  and whether TheDiscDB labels them is unknown. The string set is provisional until real
  discs say otherwise.
- Movie-disc title under **50%** of the movie runtime → unmatched.

Selection recommendation and name stay **separate decisions** — a confidently named
extra may still be recommended Skip (`naming-integration.md:133-135`).

Results take the shape of `naming-integration.md:120-131`: `TitleAssessment{
scan_local_key, classification, match_candidates[], selected_match?,
selection_recommendation, confidence?, evidence[]}`, with `MatchCandidate.source`
drawn from `{thediscdb, fingerprint, dvdcompare, runtime}` so the review UI can show
which evidence carried the match. Mirror the catalog library's
`FilmComparison → Release → Disc → Feature` shape (with `feature_type`,
`runtime_seconds`, `is_play_all`, `pointer_fid`) rather than inventing separate
episode/extra types.

**Sequencing — identification before guessing.** The main-feature, version, and
multi-movie calls are duration heuristics and a placeholder: on ambiguous discs they
misfire — a special-features disc with no main feature gets its longest title (say a 4.5h
play-all of its own appendices) claimed as the main feature, as seen on real bonus discs.
Disc identification (### 2) is the real fix: once we know the disc we know what to
*expect* to find, and classification matches against those expectations instead of
guessing. So land the catalog before investing further in main-feature/version
guessing, and have classification consume catalog expectations when a disc matches,
falling back to these heuristics for discs we cannot place. The structural facts —
clutter, duplicate, play-all — are reliable from the scan alone and need no identification.

**Current scope — every category built (step 9, 2026-12-15).** Duplicate and play-all are the
scan-only structural rules; clutter (titles under 45s and authored clutter names, among the titles
the catalog named no title for) completes them. The match-consuming half gives matched extras their
feature's category — DVDCompare's free-text `feature_type` mapped by keyword onto the naming
presets' vocabulary, with TheDiscDB's `item_type` ("Trailer", "DeletedScene") filling in where the
page names none — and keeps an extra only when the match names a real catalog title: a size
pairing to an unnamed TheDiscDB row is not identification, so those extras wait in review with
the unidentified ones. Competing cuts cite what each matched while staying in review, choosing a
cut remaining a preference. The 50%-of-runtime rule above remains design for when the
episode and alternate-cut categories return.

**The disc can name itself.** On an example disc, the engine reports attribute 49
(`ap_iaComment`) as `FPL_MainFeature` for the main feature — the same string that lives in the
disc's `BDMV/JAR/03000/bluray_project.bin`. The Name field (attr 2) is just the disc label, and
the output filename (attr 27, `Title-FPL_MainFeature_t00.mkv`) is something MakeMKV
*generates* from that comment, so the source signal is attr 49, not the generated filename. When
a disc carries it, that is identification from the disc itself and beats any duration heuristic.
The adapter reads attr 49 (2026-12-13): a title's working name is the comment unless it marks the
main feature, and the details pane shows it. Building *classification* on it still waits for more
examples — one disc is not a pattern. (Scanning this rip at the default 30s minimum length
makes engine 1.18.4 loop on its 116-second title 00001; these attributes came from a
`--minlength=3600` scan that skips it.) Update 2026-12-13, scan-verified on the Vanilla Sky combo rips (folder sources via
guiserver's `file:`): the Blu-ray's 28 playlist titles all carry authored comments —
`FPL_MainFeature` (on title 6, not first), `SF_XX_*` specials, one `SUS_BKG` — while its
5 raw `.m2ts` titles carry none; the 4K disc carries none at all (3 titles, main feature
00100.mpls). So attr 49 is disc-dependent corroboration, never a given, and `SF_` does not
imply extra: the Blu-ray has an `SF_02_AltEnding`. The two rips are the standing test case
for identification work.

**No main feature on a placed bonus disc (2026-12-20).** The Gravity bonus disc reproduced the
misfire above in a new shape: the play-all and its parts are claimed by the structural rules, then
the below-floor fallback crowned the longest title left — a 41-minute documentary — as the main
feature. The main feature's name takes the work's title, so the exact catalog match paired with it
went unused: the details pane showed the match, the Name field proposed the film. This is the
first of the catalog expectations this section called for: classification now reads the disc's
placement — a disc the catalog places on a non-film disc (`Disc.is_film` false) carries no main
feature at all, the duration heuristic is skipped, every title stays an extra, and each named match
names its title. Discs the catalog could not place — no match, or no disc, a TheDiscDB-only pairing
— keep the heuristics. The other expectations (which feature the disc should carry, competing
cuts) remain open. `tests/test_classifier.py`'s `PlacedBonusDiscTests` and `tests/test_naming.py`'s
`test_a_placed_bonus_disc_names_its_longest_title_from_its_match` cover it.

**The catalog's main movie is the classification itself (2026-12-20).** A rip log from a two-disc
set's film disc showed the bonus-disc misfire above in reverse: the disc authors the movie as its
segments — each segment a title of its own — so each full playlist's runtime is the sum of
segment titles, the play-all rule claims both playlists, and the disc loses its main feature
entirely, while the precision layer pairs every title exactly and names one playlist the main
movie (`item_type` MainMovie) and the other an Extra. The pairing is the classification, not an
exemption from one structural rule: a title a precision pairing names the main movie is classified
as the main feature — kept, high confidence, the pairing cited — and the duration heuristic, which
exists to guess what the catalog left unnamed, stands down for that disc; several MainMovie
pairings go to review as competing cuts. This matters because the disc's scraped placement cannot
be trusted to agree: the DVDCompare release the rip log's funnel chose carried a disc with no film
marker — a merged two-disc listing, the movie entry without a runtime — so the disc's `is_film`
was false, and any crowning routed through the heuristic's feature-building left the disc without
a main feature. The heuristic's materials are guesses; the exact-size pairing's are identifications,
and the identification stands against the play-all rule, the clutter rule, and the placement flag
alike. The Extra playlist stays a play-all extra for review. The interactive cut TheDiscDB calls
Extra stays an extra — crowning it a competing main-feature candidate remains open with the
competing-cuts expectation above. `tests/test_classifier.py`'s `MainMovieIdentificationTests`
covers the classification, `PlayAllTests` the play-all side, and `PlacedBonusDiscTests` the gate's
side.

**Selection is a preference, not a verdict.** The keep/skip/review recommendations are a starting
point for the review UI, not final decisions, and a few of them are really user preferences:

- **Play All is not a skip.** On many discs the play-all is what we want to keep rather than each
  individual feature. Which to auto-select (the play-all vs. the individual features) should be a
  setting; the leaning for its default (2026-12-15) is the play-all when it runs under ~10-15
  minutes and the parts above that — disc-dependent, which is why it is a setting rather than a
  rule. Regardless, we match and name everything — the play-all and all of its pieces — so
  nothing is lost whichever way the user decides. An aggregating title's segment map shows what it
  is composed of (the stock GUI surfaces the same, and our details pane now shows segment maps);
  the play-all ↔ piece linkage is visible through the map, but surfacing the linkage is a later idea.
- **Which cut to prefer.** A setting for whether to prefer theatrical, extended, or director's, or
  to select all. DiscPilot should not silently drop a cut the user wants.
- **Classification precedence is open.** v1 checked categories in a fixed order
  (duplicate → clutter → play-all → main/alternate → extra) and took the first match. Whether that
  order — or first-match-wins at all — is the right model is not settled; revisit it once the
  catalog gives us real expectations to match against instead of duration heuristics.

### 5. Naming (`naming.py`)

Presets for **Jellyfin**, **Kodi**, **Plex**, plus a **custom template**; Jellyfin and
Kodi are the primary targets. Each preset turns a matched title, year, edition and
category into a folder and filename. Model each preset as a `NamingStyle` record —
server, folder/file template, `extras_style` (`folders` | `suffix`),
`episode_code_style` (`lower` | `upper`) — the last two are real ShelfRip settings
(`ShelfRip/naming.py:75,95`) and give users control beyond the server preset.
ID-tag formats per ShelfRip: Plex `{tmdb-603}`, Jellyfin `[tmdbid-603]`,
Emby `[tmdbid=603]` (Emby deferred), Kodi none.

Riplex's `normalize.py:80-130` and `riplex/docs/naming-rules.md` are a working
reference for the Plex-shaped case; Kodi differs (per-title folders, and no
`Season XX` nesting in some setups) and needs its own rules.

Reuse and extend `filename_from_title_name()` in
`engine/adapter.py:89-97` — it already handles invalid characters and control chars.
Add what `naming-integration.md:182-190` requires: reserved device names (CON, PRN,
AUX, NUL, COM1-9, LPT1-9), trailing spaces/dots, case-insensitive collisions within
the output folder, and existing-file detection.

Keep the MakeMKV title `Name` and the output filename distinct, applying the title name
**before** the filename override — `naming-integration.md:152-155` flags this ordering
as needing verification against real MakeMKV.

The "custom template" deferred here for the TV work was revisited 2026-12-18: movie
customization became parameterized knobs on the selected preset instead (the step 12
entry of 2026-12-18); `episode_code_style` remains TV work.

Grouping followed 2026-12-19: a feature listed under a runtime-less heading is named
after the heading ("Heading - feature"), and every trailer-classified title takes the
"Trailers - " prefix in the heading's place — both settings, grouping on by default with
flatten the opt-out (the step 12 entry of 2026-12-19). The prefix was narrowed the same day
to stand in for a trailers heading only: a trailer-classified piece under another heading
keeps the heading's name (the step 13 entry of 2026-12-19).

**Implemented 2026-12-14, proposals only.** `naming.py` holds the three `NamingStyle`
presets, a `WorkInfo` record for the disc-level identification matching will fill in
(year, edition, external id — all optional until then, with fallbacks to the disc label
and title names), and `propose_names()` producing one `NameProposal` per title in the
`naming-integration.md` shape, plus the disc's library folder. Filename safety builds on
the engine's `filename_from_title_name()` and adds reserved device names, case-insensitive
collision deduplication within a folder (renames recorded in the evidence), and
case-insensitive existing-file detection (the detection and its no-overwrite rule went with
the 2026-12-18 simplification below — the rip now confirms once, then overwrites). Collisions follow
the engine's own convention (decided 2026-12-14): the
first title keeps the stem, later ones append their zero-padded MakeMKV title number
(`_t07`), so the filename still says which title produced it. The title number is a
within-scan disambiguator here, never an identity. Extras file under "Other" (Kodi: one `Extras` folder) and the suffix style
appends `-other` until matching supplies feature categories. "Other" is not a fallback
guess: Plex does not recognize an `Extras` folder — its scanner actively excludes folders
containing the word "extras", and its official extras schema is the eight category folders
plus `Other` (inline `-Extra_Type` suffixes include `-other`), which the suffix map mirrors
exactly. Jellyfin documents both `extras` and `other` as its generic catch-all, so "Other"
is correct for it too; Kodi is the server whose convention is a single `Extras` folder.
The custom template and the
episode-code styles come with the settings dialog and the TV work; `episode_code_style`
is already carried on the style record. Verified with `scripts/name_disc.py` over the
Vanilla Sky Blu-ray folder rip: all 33 titles proposed, the main feature kept the disc's
name, and the five unnamed raw `.m2ts` titles deduplicated with their title numbers.

### 6. Review UI (`ui/main_window.py`)

The review surface is the title tree's Name field (decision 2026-12-16): after an analysis
the field holds the proposal — *what you see is what rips* — clicking it still edits, and a
title with two or more distinct *named* match candidates gets them in the editor's dropdown,
best first and with each candidate's runtime — a viewing aid: picking one saves the candidate's
label and resolves the match.
The analysis also sets each row's check state to its recommendation (keep/review checked, skip
unchecked — clutter arrives unchecked, unidentified extras checked for review). The details
pane carries the scan's facts and the analysis's verdict. The user can edit, keep the original name,
or resolve a match by picking; there is no separate accept step. The settings dialog
(Metadata / Naming / Output tabs: API key, server style, extras style, output folder)
comes with step 12.

**The settings dialog is built (step 12, 2026-12-17).** `settings.py` holds the `AppSettings`
record — TMDb key (optional), naming style, extras style (None follows the preset), output
folder — persisted as JSON, in `data/` next to the executable for a portable build and
the platform's config directory otherwise; a missing or
corrupt file falls back to defaults rather than blocking startup. `ui/settings_dialog.py` edits a
copy and hands the result back; the main window persists on accept, seeds the output row from
the file, and keeps the worker's naming style current. A naming change re-renders the scan on
screen at once (2026-12-18): the folder, every row still standing at its proposal, and the rip's
names re-run under the new style — no rescan; a scan under way picks the new style up when it
lands. The output row's
own edits persist too. Collision handling was built with two modes (auto-dedupe and warn) and
simplified to one behavior on 2026-12-18 — see the step 12 entry. The custom template stays
deferred to the TV work.

**The field is the rip gate.** `_rip_edits()` stays the single path into `RipRequest`, and
it already carries exactly the names the field shows; `review.py` records how each name came
to stand — the proposal, an edit, or the engine's — and each match resolution.

All network work runs on the existing `EngineWorker` QThread so the UI never blocks.

## Files

New: `fingerprint.py`, `naming.py`, `matcher.py`, `review.py`, and the rest of `catalog/`
(`thediscdb.py`, `tmdb.py`), plus `tests/fixtures/*.json`. Built so far: `analysis.py`
with `tests/test_analysis.py` and `tests/test_worker_analyze.py` (step 10a), `discinfo.py`
with `tests/test_discinfo.py` (Approach 1), `classify.py` with `tests/test_classifier.py`
(main feature, the duplicate/play-all/clutter rules, and the match-consuming categories),
`catalog/base.py`,
`catalog/cache.py`, and `catalog/dvdcompare.py`
with `tests/test_catalog_cache.py` and `tests/test_catalog_dvdcompare.py`, `fingerprint.py`
with `tests/test_fingerprint.py`, and `catalog/thediscdb.py` with
`tests/test_catalog_thediscdb.py` plus the `scripts/thediscdb_lookup.py` checkpoint,
`naming.py` with `tests/test_naming.py` plus the `scripts/name_disc.py` checkpoint,
`review.py` with `tests/test_review.py` and `tests/test_review_field.py` (step 11), and
`settings.py` with `tests/test_settings.py` plus `ui/settings_dialog.py` with
`tests/test_settings_dialog.py` and `tests/test_settings_wiring.py` (step 12),
`tests/test_rip_wiring.py` (the step 12 follow-up), and `paths.py` with
`tests/test_paths.py` (the portable data directory, 2026-12-18),
`tests/test_selection_wiring.py` (the Movie row's selection combos, 2026-12-19), and
`decision_log.py` with `tests/test_decision_log.py` (the rip-time decision log, 2026-12-19).

Modified: `engine/adapter.py` (parsed numerics + structured track facts),
`application/worker.py` (catalog + analysis slots on the existing QThread),
`ui/main_window.py` (analysis surfacing and review in the Name field), `pyproject.toml` (new packages, possibly
`httpx`/`beautifulsoup4` and the Python floor), `THIRD_PARTY_NOTICES.md` (attribution
as files land).

ShelfRip and Riplex are both MIT; `naming-integration.md:203-205` requires preserving
notices when source is reused, so update `THIRD_PARTY_NOTICES.md` when porting specific
functions.

## Verification

1. **Unit tests, no network.** Commit small disc/title JSON fixtures modelled on
   `riplex/tests/fixtures/chernobyl_disc1.json` (shape: `{disc_name, disc_type,
   titles[], expected{}}`). Cover: fingerprint over a synthetic `BDMV/STREAM` and
   `VIDEO_TS` tree; the size fallback requiring ≥2 hits; duplicate/clutter/play-all
   classification; filename sanitization and collisions; a disc with no catalog
   match. Test files: `test_discinfo.py` (built), `test_classifier.py`,
   `test_matcher.py`, `test_naming.py` (reserved names, collisions),
   `test_catalog_dvdcompare.py`, `test_catalog_thediscdb.py`, and
   `test_naming_workflow.py` for the scan → analyze → name → review → rip-plan path
   over fixtures.
2. **Client tests against a stubbed transport**, following
   `riplex/tests/test_tmdb_provider.py`. The library's `DVDCOMPARE_BASE_URL` override
   makes this straightforward.
3. **Run the suite:** `pytest` in the `discpilot-dev` conda env, plus `mypy` (already
   configured in `pyproject.toml`).
4. **Real-disc acceptance on Windows/MakeMKV 1.18.4** — the only way to validate the
   fingerprint path and the name-then-filename ordering. Test at minimum: one movie
   disc, one multi-disc TV set, one older DVD, and one disc TheDiscDB does not know
   (to exercise the DVDCompare-only path). Confirm proposed names, Skip recommendations
   for menus/warnings, and that a multi-title rip produces distinct files.
5. **Coverage measurement**, since source thinness is the open risk: run the pipeline
   over ~10 real discs and record which source answered and whether the match was
   accepted as-is. That number decides how much TheDiscDB work is worth. The decision
   log (step 13's entry) appends exactly this per rip, so the measurement reads off
   the log file.
6. **Offline check:** with no network and a cold cache, the app must still scan, show
   original names, and rip — with lookup failures reported clearly and never presented
   as a confident match (`naming-integration.md:97-99`).

## Order of work

1. **Licensing `dvdcompare-scraper`** — resolved 2026-12-13: use is
   permitted (README usage guidance; the package powers Riplex's disc lookup), so
   DiscPilot depends on the library. Still unlicensed at 0.1.20; the decision and its
   basis are recorded in `THIRD_PARTY_NOTICES.md`.
2. Comparable facts + label parsing — **complete**: the parsing helpers
   (`parse_duration_seconds`, `parse_size_bytes`, `label_key`) + `test_discinfo.py`
   committed 2026-12-12; the `DiscFacts`/`TitleFacts`/`TrackFacts`/`VideoFacts` model
   with its builder and the parsed numerics on `engine/adapter.py` committed 2026-12-12.
3. Catalog interface + DVDCompare integration — **complete** 2026-12-13:
   `catalog/base.py` (frozen models mirroring the library's shape, `CatalogMiss`/
   `CatalogUnavailable` errors, the `CatalogSource` protocol), `catalog/cache.py`
   (SHA1-keyed JSON TTL cache with namespace versions), `catalog/dvdcompare.py`
   (synchronous adapter: per-lookup `asyncio.run()`, 3s pacing, 30-day film cache),
   and the `scripts/dvdcompare_lookup.py` checkpoint. TMDb remains.
4. Classification and selection recommendations — **complete** 2026-12-15: the main-feature
   scope built 2026-12-12 (`classify.py`, `scripts/classify_disc.py`), the structural rules
   and the match-consuming half at step 9. The checkpoint now takes an optional film query
   and runs the catalog match alongside the classification.
5. TheDiscDB client + fingerprint, as the precision layer — **complete** 2026-12-13:
   `fingerprint.py` (the MD5-over-file-sizes content hash for BDMV/STREAM and VIDEO_TS,
   plus the DVD legacy hash), `catalog/thediscdb.py` (GraphQL fingerprint + title-size
   lookup, title pairing, and the size-hit trust gate), and the
   `scripts/thediscdb_lookup.py` checkpoint. The checkpoint was exercised 2026-12-13 against
   the Vanilla Sky 4K + Blu-ray combo folder rips on Linux: both content hashes matched
   TheDiscDB, and both discs resolved to the same 2-disc release. The Windows real-drive
   fingerprint test is done as well (confirmed 2026-12-14).
6. Naming rules + the three layout presets — **complete** 2026-12-14: `naming.py`
   (Jellyfin/Kodi/Plex presets, `WorkInfo`, `NameProposal`, filename safety with reserved
   names, collision dedup and existing-file detection) with `tests/test_naming.py` and the
   `scripts/name_disc.py` checkpoint. Matching and the review UI consume these.
7. **Matching — the DVDCompare funnel** (`matcher.py`) — **built** 2026-12-14: search
   the disc's title to candidate film pages, filter by the scan's format (UHD/BD/DVD,
   inferred from the longest title's video resolution because `disc_type` is unpopulated
   in the pipeline), pick a release (American first, then the one the scan pairs best with),
   pick the disc that fits the titles best, and pair titles to features by runtime — the
   funnel Approach 3 describes.
   **Candidate ranking replaced 2026-12-16** (step 8's Street Fighter observation): the
   format partition alone preserved the search's order — alphabetical here — so a page
   whose title merely contains the query won. Candidates now rank by relevance to the
   query, then format, then distance to the work's year when the precision layer's item
   supplies one, with search order the last tiebreak. Relevance scores the page's whole
   title chain, not just the part before the first "AKA": the page's own name exactly is 3,
   its own name leading or any alias matching it is 2, its own name containing the query
   is 1, and an alias that merely contains it is nothing — chains collect franchise and
   series names. The first cut at this scored only the primary title, which throws away
   the page whose second or third name is the one the disc carries; names are compared
   casefolded, with parentheticals and a leading article dropped.
   Greedy closest-first one-to-one assignment; equidistant features stay unresolved;
   disc confidence caps at medium because DVDCompare pairing is runtime-only.
   `MatchCandidate` moved from `classify.py` into `matcher.py` so classification can
   import it and the dependency graph stays acyclic. `tests/test_matcher.py` and the
   `scripts/match_disc.py` checkpoint. Exercised 2026-12-14 on Linux over both Vanilla
   Sky folder rips — findings feed step 8 — and confirmed working on Linux and Windows
   the same day.
   **The chapter pass built 2026-12-19** (the wide test's storyboards pair by neither
   source — nothing in them carries a runtime): a title the runtime left unassigned —
   nothing within tolerance, everything close taken, or the choice ambiguous — pairs to an
   image-only feature by chapter count, the count standing in for the runtime. The image
   count parses out of the feature_type text ("(16 images)") into `Feature.image_count`
   and `Feature.parent_title` carries the runtime-less heading a feature is listed under,
   both re-derived on cache load so old entries carry them; no scraper fork. Exact counts
   pair first and a few off are tolerated (`CHAPTER_TOLERANCE`), each feature used at most
   once, under the runtime pass's ambiguity margin with an exact count and a strictly worse
   runner-up separating; the pairing cites the count and notes when the runtime had seen
   the title but placed none on it. A runtime pairing always wins — the chapter pass picks
   up only what the runtime left. **The chapter alternatives built 2026-12-19** (the wide
   test's 32-second title, whose true match never reached its dropdown): a runtime placement
   once hid the chapter evidence, so the image-only features a placed title's chapter count
   fits now ride along among its candidates, best first, after the runtime's, with the
   evidence noting the fit. The selection does not move — chapters stand in for a runtime the
   page does not list, not against one it does: a coincidental exact runtime and an exact
   chapter count cannot be told apart at pair time, so the dropdown settles it.
   `Feature` gained the two fields; `tests/test_matcher.py`'s
   `ChapterPairingTests` and `tests/test_catalog_dvdcompare.py` cover the pass and the
   parsing.
   **The released-title fallback built 2026-12-19** (the wide test's mispaired 32-second
   title arrived with nothing matched): a dispute releases a title's runtime claim and the
   release voids it — the stronger claim settled the feature — so the released title falls
   back to its chapter count: an image-only feature of the chosen disc no other title holds
   takes the title when the counts separate cleanly, under the chapter pass's own ambiguity
   rule, one feature per title in title order. The chapter match selects here where the
   alternatives above only offer: the runtime it replaces was voided by identity, not merely
   doubted, and the release note stays in the evidence beside the placement. The chosen disc's
   own listing is what it pairs against; `tests/test_matcher.py`'s `ContestedFeatureTests`
   cover the fallback.
   **The group-flow swap built 2026-12-19** (the wide test's two 16-chapter, 16-second titles
   both matched image-only listings exactly and the page order placed them swapped): the chapter
   greedy settles a perfect tie in page order, which is arbitrary, and disc titles flow through
   the page's groups in order — so two chapter-placed titles that tie at the same chapter fit
   exchange placements when one title's immediate neighbors' matched headings sit under the
   feature the swap would give it and neither side's neighbors argue for keeping. Each title
   takes part in at most one exchange; without neighbor evidence the page order stands, and the
   exchanged titles' evidence cites the neighbors' groups. `tests/test_matcher.py`'s
   `GroupFlowTests` cover the rule.
8. **Matching — precision and combos**: prefer the TheDiscDB fingerprint/size pairing
   when it hits (title pairing already lives in `catalog/thediscdb.py`); cross-fill
   missing fields from the page's sibling discs and releases, flagging disagreements;
   and link a disc to a film page already ripped in an earlier session. Trails 7 — the
   funnel works without it. Observed 2026-12-14 (`scripts/match_disc.py` over the Vanilla Sky folder
   rips): none of the three DVDCompare candidate pages lists the main feature as a
   feature — the 4K page's disc 1 carries no features at all, the Blu-ray and generic
   pages list extras only — so on these pages the main feature pairs with nothing by
   runtime and the disc stays low confidence even when every extra pairs exactly. TheDiscDB's
   per-title pairing upgrades a disc only for the fraction it knows; for the rest,
   duration-based classification (step 9) remains the fallback. Also worth
   considering a cross-page fallback when the format-preferred page cannot pair the
   longest title — built 2026-12-16, see step 8. The Blu-ray rip also carries
   duplicate MPLS playlists (the same content under both a descriptive and the film's
   name); the one-to-one assignment handles them, and step 9's structural rules should
   mark them duplicate. **The precision half built 2026-12-14** (first chunk of this
   step): `match_disc` takes `precision`, the trusted TheDiscDB candidates best-first
   exactly as `TheDiscDbCatalog.lookup` returns them — the caller computes them, because
   fingerprinting needs the source's file layout and `DiscFacts` does not carry it. The
   best candidate wins; a pairing that hits becomes the title's selected evidence
   (`MatchCandidate.source = thediscdb`, ahead of the runtime candidates, which stay
   visible), and a candidate that pairs every title lifts the disc to high confidence
   even when the film page paired nothing — the Vanilla Sky 4K case above. A partial hit
   floors at low; precision may lift a DVDCompare result but never lower it.
   **The unnamed-row rule built 2026-12-19** (the wide test's "Recruiting Center" showed
   unnamed on the combined match while the pinned release's raw result named it): a
   pairing whose TheDiscDB row names no title — `MatchCandidate.named` false — stands as
   the selection only when no named candidate is there to keep, and never displaces one.
   It identifies the row, not the content, so on a title DVDCompare already named by
   runtime the page's name stands and the pairing rides as evidence; only where nothing
   named exists does the unnamed pairing become the selection. The rule is why the
   combined match and a pinned release agree on the name.
   `scripts/match_disc.py` now runs the TheDiscDB layer alongside the funnel, with
   fingerprinting as its primary path: a `file:` source carries its own folder and
   fingerprints it, any other source fingerprints the folder given with `--fingerprint
   ROOT` (the disc's mount point on Linux, the drive-letter path on Windows — a scan
   string like "disc:0" does not say where the disc's files live), and only a source
   with no folder to walk falls back to the title-size probe. A TheDiscDB failure is
   reported and never sinks the run. Confirmed on a real Windows drive 2026-12-14 by
   both methods (`--fingerprint "D:\"` and the size-probe fallback). **The sibling
   cross-fill half built 2026-12-14** (second chunk): when the chosen disc lists a
   feature without a runtime, the missing runtime fills from the closest sibling on the
   same page — the chosen release's other discs first, then the page's other releases —
   all data the scraper already returned, so no extra requests. Feature identity is the
   normalized title (casefolded, parentheticals dropped), so a feature spelled with a
   parenthetical on one disc and without it on a sibling is one feature. A feature fills
   only when every sibling that names it agrees on one runtime; siblings that disagree
   leave it unfilled and are flagged in the disc's evidence, never averaged or guessed.
   A runtime the page lists itself is never overwritten, and a title paired to a filled
   feature carries a note citing the sibling disc and release it came from. **The
   group-split extension built 2026-12-14** (third chunk): a grouped entry whose title
   names several features a sibling lists separately — the merged photo-gallery +
   intro entry on the Vanilla Sky page, say — is replaced by those pieces, so the titles
   the disc really carries can pair. A sibling names a piece when its title contains the
   other's or shares at least three quarters of the shorter title's words (no stemming:
   "Trailers" is not "Teaser Trailer"); only siblings with a runtime count, and the
   pieces all come from the one closest sibling disc that names any of them, each
   carrying its citation and the disc's evidence citing the split. The same chunk
   refined the runtime ambiguity check to weigh only the features still free for a
   title: a feature another title holds at a closer runtime is not an alternative, so
   the intro title — 8s from the split-in intro, 6s from a trailer that a Δ0 title
   already holds — pairs instead of going to review. **The sibling rescue built
   2026-12-14** (fourth chunk): the likelier shape is the chosen disc's page
   listing *no entry at all* for a feature a sibling release carries. A title the
   release's own listing leaves unresolved — nothing within tolerance, or everything
   close held by another title — is matched from a sibling disc's feature whose name the
   listing does not already cover, assigned closest-first and one-to-one so a feature a
   better-fitting title claims is not handed to a worse one, under the same ambiguity
   margin and runtime bands, each pairing citing its disc and release. The rescue runs
   after the disc is chosen, so disc selection still scores on each disc's own listing.
   Verified by stripping the grouped Photo Gallery entry from the cached page and
   re-running the funnel: the gallery and intro titles pair from the Warner release at
   the same deltas the split produced, the deleted-scene playlists that would crowd the
   intro keep no match, and the real page's output is unchanged — its unmatched titles
   have no runtime-bearing sibling feature the listing does not already cover. The
   cross-session link remains. **The cross-page fallback built 2026-12-16**: the funnel now pairs
   the scan against the best few ranked pages instead of committing to the first that fetches.
   Pages are fetched and paired in rank order and the outcome that placed the disc's main feature
   carries, then the one placing more titles at closer runtimes; fetching stops at the first page
   that places the main feature and at `MAX_PAGE_FETCHES`. The precision work's year narrows what is
   fetched *when there is one* — a page dated more than `_WORK_YEAR_WINDOW` years from the work is
   another film however well its title matches, and is not worth a fetch — and most discs get no
   precision hit at all, so the ranking stands unfiltered for them; the year rule is an economy, not
   a dependency. Falling back to the unfiltered ranking when the rule would leave nothing. The
   verdict is evidence, so a page compared and rejected says so.
   **Observed 2026-12-16 on a real
   disc** (the Street Fighter ISO, Windows): the candidate ranking carries no relevance
   signal — format partition only, search order otherwise, which the search returned
   alphabetically — and the page is fetched before any pairing is considered, so the funnel
   settled on "Arena of the Street Fighter" (2012), a page whose title merely contains the
   query, while TheDiscDB paired the disc exactly to Street Fighter (1994), 30/30 size hits.
   The naming half is fixed (step 10a: the precision item's identity now wins), and relevance
   ranking is built (step 7, scoring the whole alias chain). Re-running over the ISO: page 14806
   (Street Fighter 1994, Blu-ray) ranks first and is chosen — the American Mill Creek release, the
   real extras pairing at 0-4s deltas, the group splits firing — while the same film's unformatted
   page (4599) sits third, below the Blu-ray page. The main feature pairs with nothing on any of the
   three 1994 pages (they list extras without the film's runtime), so the fallback fetched 14806,
   4599 and 23336 — the 1974 pages ruled out by the work's year — compared them (10/30, 7/30 and 4/30
   titles placed) and kept 14806: the fallback confirmed the ranking rather than overriding it, and
   the disc's main feature stays with the TheDiscDB pairing. **Also 2026-12-16:
   the summary line names the page and release it chose** — confidence and pairing counts are
   carried by the precision layer and read the same whichever page the funnel committed to, so
   the GUI's one line could not show that a ranking fix had landed.
9. **Classification v2** (`classify.py`): consume the match — extras take their
   `feature_type` category instead of the "Other" fallback, and competing cuts resolve
   against what the disc actually holds — plus the structural rules that need no
   identification (duplicate, play-all, clutter). Keeps the `TitleAssessment` shape.
   **The structural-rules half built 2026-12-15** (first chunk): duplicate and play-all
   detection from the scan alone, running before main-feature selection. Duplicate is the
   Riplex rule — same resolution, runtime within 5s, identical byte size — and the kept
   copy is the one with chapters (observed on the Vanilla Sky rips: every playlist twin
   carries a chapter count where its raw `.m2ts` twin carries none, and this is common for
   features), then more tracks, then an authored name, then the lower title number; the
   skipped copy cites the keeper and the reason. Play-all: the candidate plays ≥2 clips,
   every part plays only the candidate's clips, and the parts' runtimes add up to the
   candidate's within max(10s, 2%) — the 2% matters because the real
   `SF_12_DS_00_PlayAll` on the Vanilla Sky Blu-ray sits 20s under its parts' sum, one
   clip having no title of its own, so exact clip coverage would miss it. A play-all is
   never skipped: it stays extra/review citing its parts, the play-all-vs-pieces choice
   remaining the user preference the plan records. Segment maps count only for `.mpls`/
   `.m2ts` sources — DVD segment numbers are per-title. Duplicates are excluded from
   play-all part sums and from the version split, so twins cannot double-count a part.
   Verified over both Vanilla Sky rips with `scripts/classify_disc.py`: the Blu-ray's five
   raw `.m2ts` twins all duplicate/skip citing chapters, the deleted-scenes play-all is
   extra/review citing its 12 parts, and the main feature is unchanged; on the 4K the main
   feature's own raw `.m2ts` twin duplicates/skip and the chaptered playlist is kept.
   **The match-consuming half and clutter built 2026-12-15** (second chunk): `classify_disc`
   takes the `DiscMatch` and carries each title's pairing onto its assessment. Matched
   extras take their feature's category — DVDCompare's `feature_type` is free text, mapped
   by keyword onto the naming presets' vocabulary (documentary → behind the scenes, the
   closest bucket), and where the page names none TheDiscDB's `item_type` fills in
   (Trailer, DeletedScene; "Extra" and the main-movie types name no extras category), the
   page's finer grain winning where both exist. An extra is kept only when its match names a
   real catalog title: a TheDiscDB row with no description names itself by index alone ("TheDiscDB
   title 78"), and `MatchCandidate.named` marks those — a size pairing to an unnamed row is real
   but not identification, so such an extra waits in review, as an unidentified one does. A
   precision pairing lifts the main feature's confidence to high. Competing cuts that matched cite
   what each is — "which to keep is a preference" — and stay in review, as the cut choice is a
   preference; cuts paired only by index identify nothing, so they still await identification.
   Clutter: under 45s or an authored name matching the regex above, skipped as reviewable
   suggestions, exempt when the catalog named a title for it — a pairing to a row that names no
   title claims nothing (2026-12-16; the exemption used to cover any pairing, which on a
   size-paired disc like the Street Fighter ISO swallowed every junk title whole). The play-all's
   parts are exempt too — the structural rule has already considered them content segments, so
   the duration heuristic does not second-guess them into clutter. Order: duplicate → play-all →
   clutter → version split. **The `named` flag now reaches naming (2026-12-16)**: an extra takes its match's
   name when the match named one — the catalog's "Credits" over a disc's authored "SF_12_Credits" —
   and keeps its working name when the row names no title, a placeholder identifying a row rather
   than content. `naming.py`
   passes a known category to the extras folder/suffix, so a matched extra files under its
   category instead of "Other". Verified over both Vanilla Sky rips: the Blu-ray's two
   trailers and its alternate ending take their categories from TheDiscDB's item types,
   the three featurettes from the page's, and the play-all and the five twins keep their
   first-chunk verdicts; the Blu-ray's 30s background clip matched a TheDiscDB row, so the
   match gate exempts it from clutter — under the narrowed exemption of the follow-up below that
   unnamed pairing exempts nothing and the clip is clutter. On the 4K the 110s unnamed title
   stays extra/review (unmatched, over the threshold — a trailer, not clutter). `scripts/classify_disc.py`
   takes an optional film query and runs the match alongside.
   **The no-name skip was retracted the same day; clutter expanded instead (2026-12-16)**: an
   earlier pass made unnamed extras SKIP outright; the Street Fighter pass then showed the real
   defect was junk arriving as content — the any-pairing exemption kept every short title out of
   clutter on a disc where all 30 titles paired, and an unnamed 5:00 title took "interviews"
   from a runtime guess onto a DVDCompare interview feature. So unnamed extras are back in
   review (checked), and both the clutter exemption and the category lookup now require a
   *named* match — a runtime assignment to a page feature is a guess, not identification.
   Street Fighter re-run: 5 clutter skips (30–40s, unnamed), the
   named trailers/making-of/deleted scenes still keep their categories, the play-alls and all
   their parts sit in review, and the 5:00 title is a plain extra; Vanilla Sky is unchanged bar
   the 30s background clip, now clutter.
10. **Pipeline wiring — the UI bridge**, split so the risky backend and the UI land
    separately:
    a. **`analyze()` on the worker (no UI)** — **built** 2026-12-16: `analysis.py` holds
       `analyze_disc()`, the whole chain (discinfo → TheDiscDB precision → DVDCompare match →
       classify → name) in one call, and `DiscAnalysis{facts, match, assessments, naming}`, the
       stable result type the UI consumes — not a stub. A "file:" source fingerprints its own
       folder; any other source looks TheDiscDB up by title sizes (the pipeline cannot know a
       disc's mount point). Catalog failures degrade the analysis — the scan alone still
       classifies and names — and are reported on the message log, never raised as a match.
       The worker's `analyze()` slot runs automatically at the end of every `scan()` and emits
       `analysis_completed`; the one-line summary ("analysis: confidence high; 33/33 title(s)
       paired, N named; page '…' (1994), release '…'; …; folder '…'") goes to the existing message
       log — the Windows checkpoint. The named count sits beside the paired one because TheDiscDB
       pairs rows that name no title: on the Street Fighter ISO all 30 titles paired and 19 of those
       rows carried no description, so "30/30 paired" read as though the disc came back named when
       only 11 of its titles do.
       `TheDiscDbCatalog` grew a `close()` so the per-call HTTP client is released. Verified
       end-to-end over the Vanilla Sky Blu-ray folder rip: the precision layer lifted the disc
       to high confidence, the film page named the folder "Vanilla Sky (2001)
       [imdbid-tt0259711]", matched extras took their categories, the twins skipped, and the
       unnamed TheDiscDB rows wait in review. No `review.py` yet. Follow-up 2026-12-16: the work
       identity naming uses now comes from the TheDiscDB item when the precision layer hit, ahead
       of the film page — the Street Fighter ISO was placed on a 2012 page by a query merely
       contained in its title, while TheDiscDB had paired the disc exactly to the 1994 film
       (step 8's observation); the folder now names the disc's actual work.
    b. **Read-only surfacing (tiny UI):** connect to that result and show classification +
       proposed names as rows in the *existing details pane* — no new columns, widgets, or
       panel. This makes the pipeline visible in the app without building the review panel.
       **Built 2026-12-16**: the window connects `analysis_completed` to `_show_analysis()`, which
       hangs each title's rows on that row (`_ANALYSIS_ROLE`) and the details pane appends them
       under the scan's own facts — Classification, Recommendation, Confidence (only when the
       classifier earned one), Match (label and source, marked "no name" when the TheDiscDB row
       names no title), Proposed name, Proposed filename. Titles are matched by their MakeMKV
       number, since the analysis keys its titles by a scan id of its own; a rescan rebuilds the
       rows and drops the old analysis with them. Nothing is editable and no name, selection or
       check state changes — deciding among these is step 11.
11. **Review UI — `review.py` + the review surface:** a `review.py` holding
    assessment/proposal state with accepted-vs-proposed tracking, and a per-title review
    surface: edit, keep the original, resolve an ambiguous match, or leave it unknown
    (`docs/architecture.md:174-177`). Split 2026-12-16 into the headless state (a) and the
    panel (b), mirroring step 10's split; the panel was replaced the same day by review in
    the Name field.
    a. **`review.py` (no UI)** — **built** 2026-12-16: `ReviewSession` over one `DiscAnalysis`
       records each title's decisions — accept the proposal, a typed edit, keep the engine's
       original, or nothing yet (`TitleDecision`, name statuses proposed/accepted/edited/
       original) — plus the ambiguous-match decision: resolve to one of the assessment's
       `match_candidates` or leave it unknown. Decisions attach to the current scan only; a
       rescan gets a fresh session, and writes to a key the analysis does not carry are errors
       (naming-integration.md's never-reapply rule). `effective_name()` is the accepted-values
       read. No rip behaviour changes: nothing imports the
       session yet. `tests/test_review.py`.
    b. **Review in the Name field, not a panel** — **built** 2026-12-16, twice. A "Naming
       review" panel landed first, and the Windows pass the same day rejected it: the controls
       sat apart from the field users actually look at, and Accept appeared to change nothing.
       The rework (decision 2026-12-16, recorded in the table above) makes the row's Name field
       the review surface: after an analysis it holds the proposal — *what you see is what rips*
       — clicking it still edits, and a title with two or more distinct ranked match candidates
       gets them as an editable combo's dropdown, best first; picking one sets the name and
       records the match resolution. Every field change derives a decision by comparison: the
       proposal (or an empty field) is undecided, the engine's name is keep-original, any other
       text an edit. The engine's name stays visible as a details-pane fact whenever the field
       holds something else. `_show_analysis` writes the proposals under a flag so its own writes
       record no decisions; a rescan drops the session with the rows. `ReviewSession` grew
       `reset_name()` (a reverted name edit is not an un-resolved match). `tests/
       test_review_field.py` covers the derivation, the dropdown rule, and that a rip carries the
       visible names. More tweaks from the same Windows pass (2026-12-16): the dropdown
       entries carry the matched feature's runtime — "Credits (0:56)" — which needed
       `MatchCandidate` to grow `runtime_seconds`; the suffix is a viewing aid only, and picking
       an entry saves the label alone (a same-day fix stopped the suffix traveling into the
       field), and unnamed TheDiscDB pairings ("TheDiscDB
       title 16") are left out of the dropdown entirely — the details pane already shows what
       the pairing is. The analysis sets each row's check state to its recommendation: keep and
       review check the title, skip unchecks it — junk the classifier skips arrives unchecked,
       unidentified extras arrive checked for review. Telling keep
       from review in the check state is deferred as future UI polish — the checkbox is binary,
       and the Recommendation stays visible in the details pane meanwhile. The "Engine name"
       details row is gone as redundant: the working name *is* the authored comment
       (`title_display_name`), which the pane's Comment fact already carries, except for the
       main feature's disc-label fallback.
12. **Review UI — settings**: the Metadata / Naming / Output settings dialog
    (TMDb key optional — the app is fully usable without one). The rip gate became the Name
    field itself with the 2026-12-16 decision (step 11b), so `_rip_edits()` already carries
    exactly the names the field shows; what remains is the dialog and any validation it needs.

    **Built 2026-12-17.** `settings.py` (the `AppSettings` record, JSON persistence in the
    platform config directory, defaults for anything missing or invalid) and
    `ui/settings_dialog.py` (three tabs: TMDb key; server style and extras style; output folder
    and collision handling). The main window loads the file at startup, seeds the output row,
    keeps the worker's naming style current for the next analysis (superseded 2026-12-18 — a
    naming change now re-renders the scan on screen; see the customization entry below), persists the output row's own
    edits, and honours the collision setting at rip time: auto-dedupe (default) is unchanged
    behavior, warn asks before ripping over `naming.find_output_conflicts()` — case-insensitive
    duplicates within the selected set and files already in the output folder. The custom
    template and the episode-code styles stay deferred to the TV work (decision 2026-12-17;
    superseded for movies by the 2026-12-18 customization entry below — episode-code styles
    remain TV-only).
    Verified with `tests/test_settings.py`, `tests/test_settings_dialog.py`,
    `tests/test_settings_wiring.py`, and the new conflict/worker-style cases in
    `tests/test_naming.py` and `tests/test_worker_analyze.py`; the Windows pass is the
    acceptance milestone (full scan → review in the field → rip with the dialog).

    **Follow-up, same day — the proposals reach the rip.** The first Windows pass found the
    server-style setting made no visible difference, and the cause ran deeper than the presets:
    the proposal's `filename_stem`, `output_subfolder`, and the disc's library `folder` never
    reached the rip at all. The rip gate derived output names from the Name field through
    `filename_from_title_name` and the engine wrote flat into the output folder, so the folder
    only ever appeared in the status line and "Proposed filename" was not necessarily what
    ripped. The wiring (decision 2026-12-17): `RipRequest` carries a per-title destination
    relative to the output folder, and the worker saves one engine job per destination — the
    engine rejects path separators in filenames and saves one folder per job, so subfolders mean
    grouped jobs, which keeps the engine's own per-folder checks (duplicate filenames, existing
    files). Each selected title's filename follows the Name field as ever: the proposal's stem
    when the field still stands as the proposal left it, the edited text derived otherwise — and
    the destination is the library folder plus the title's extras subfolder, edited names
    included (an edit changes the name, not the layout). Titles with no analysis rip flat, as
    before. Auto-dedupe now applies to the wired names per folder (`naming.dedupe_output_names`,
    the engine's `_t07` convention); warn's ask lists conflicts per destination folder, prefixed
    with the folder. The details pane's row is "Output path" and shows the wired path relative
    to the output folder, so the pane, the ask, and the saved files all agree. Known loose end:
    `EXTRAS_FOLDERS` — the canonical title-case folder names — is dead code; `extras_folder`
    returns the classification's own string ("trailers", "deleted scenes") and the tests pin
    that. Left as is; revisiting it would change existing proposal output. *(Resolved
    2026-12-18: the tuple is deleted — the customization entry below generalizes extras
    placement instead, with defaults that keep the classification's own strings.)*

    **Simplified 2026-12-18 — collision handling is one behavior, no setting.** The call
    after the first Windows pass: the warn mode and its setting are gone. The one behavior:
    filenames dedupe within a folder by appending the MakeMKV title number (the engine's `_t07`
    convention), and files already at a destination are overwritten after one confirmation —
    the rip asks how many files will be overwritten (the first five names listed, the rest
    counted), Yes replaces them, No cancels and leaves the names to the user. The engine
    refuses to save over an existing output, so the worker clears each group's destinations
    before the engine call. Gone with it: `settings.collision_handling`, the Output tab's
    combo, `naming.find_output_conflicts()`, and `naming.detect_existing()` — dead code whose
    "never overwrite" contract this decision reverses; the naming spec's rule
    (`docs/naming-integration.md`) is updated to match. A settings file saved before the change
    keeps its stale `collision_handling` key, which loading ignores.

    **Portable data directory, 2026-12-18.** Alongside the collision simplification, portable
    builds became self-contained: `paths.py`'s `portable_data_dir()` anchors to the
    executable's folder in a portable build (the Windows build is PyInstaller onedir), so the
    app keeps `settings.json` and the catalog cache under `data/` next to `DiscPilot.exe`,
    while a source run keeps the platform conventions — a conda env never gains data files,
    and the dev scripts keep sharing the platform cache. An unwritable executable folder
    (Program Files, a read-only share) falls back to the platform location. Old `%APPDATA%`
    settings are not migrated; the portable folder starts fresh. MakeMKV's own state
    (`~/.MakeMKV/settings.conf`, the registration key) belongs to the engine and stays outside
    the folder. Verified with `tests/test_paths.py`; the Windows check folds into the
    roadmap's portable-release item.

    **Naming customization, 2026-12-18 — knobs on the three presets, not a fourth style.**
    The ask was a custom option alongside Jellyfin/Kodi/Plex; the shape settled on the same day:
    customization is parameterized knobs layered on the *selected* preset. A fourth "custom"
    style would have to pick a server anyway, because the presets encode per-server behavior in
    code (id-tag shapes, edition markers, single-folder extras), and the settings model already
    has the pattern — `extras_style` None follows the preset, a set value overrides it. Settings
    will hold the preset plus overrides, and `resolved_style()` composes the effective
    `NamingStyle` before `propose_names()` ever sees it; old settings files keep loading, new
    fields defaulting to "follow preset" so behavior is unchanged until someone touches a knob.

    The knobs, with the data each draws on: **year in folder / year in filename** (separate
    toggles; `WorkInfo.year`), **edition in filename** (`WorkInfo.edition`), **id tags** on/off
    (`WorkInfo.external_id` — TheDiscDB's tmdb/imdb, else the page's imdb), **resolution tag**
    (the main feature's `VideoFacts.resolution`, mapped to "2160p"/"1080p"/"720p"/"576p"/"480p";
    off by default — Plex's docs discourage resolution in movie names and Kodi never uses it),
    **audio tag** (the first non-commentary audio track's codec short, e.g. " DTS-HD MA"; off by
    default — Atmos is not a codec short, so a track carrying it tags as its base codec until a
    real-disc dump shows where Atmos lives), and **extras placement**: category folders vs. one
    folder with a custom name, via a new `extras_folder_name` on the style (Kodi's preset carries
    "Extras"), orthogonal to the existing folders/suffix `extras_style`. The dead `EXTRAS_FOLDERS`
    tuple is deleted; the extras folder is still the classification's own string by default.

    The headless half is **built 2026-12-18**: the `NamingStyle` knobs (defaults preserve each
    preset's stock output), `{resolution}`/`{audio}` template placeholders, `resolution_tag()`
    and `audio_tag()` — tags name the disc through its main feature, or its first video-bearing
    title when the classifier placed none — and the `extras_folder()` generalization.
    `tests/test_naming.py` covers each knob, both tag helpers, and the extras override; the full
    suite passes and mypy is clean. No user-visible change yet.

    **Chunk B built the same day — the settings and the dialog.** `AppSettings` grew the six
    knobs and `extras_folder`: None follows the preset's choice, "" forces category folders even
    for a preset that names one (Kodi), and a name forces every extra into that single folder.
    `resolved_style()` composes all of it. Old settings files load with defaults for the new keys;
    a corrupt value falls back the same way the existing keys do.

    The knobs are **pins, not values** (`Optional[bool]`, None = follow the preset), because the
    presets' defaults differ per server and a stored bool cannot tell "user chose" from "preset
    said". Each dialog checkbox shows the effective value (pin, else the selected preset's) and
    toggling it pins the new value; changing the server style releases every pin and re-seeds the
    checkboxes, and the extras-folder controls back to following the new preset — the
    first build was caught retaining toggles across a style switch and showing identical defaults for all
    three presets. The per-server defaults come from the servers' own naming docs: year on
    everywhere (all three recommend it), edition on, id tags on for Jellyfin and Plex but **off
    for Kodi** — Kodi v21 Omega's scrapers do read the bracketed `[tmdbid-…]` tag the knob turns
    on, but it is optional there and rare in practice, so the knob exists and the default stays
    off — and resolution/audio off everywhere (no server's naming docs use them in movie names;
    Plex's docs actively discourage it). Sources: jellyfin.org's movie-library docs,
    support.plex.tv's movie naming and local extras articles, and kodi.wiki's Naming video files,
    Video extras and TMDB scraper pages. The presets encode that split: Kodi carries
    `include_id=False` and `extras_folder_name="Extras"`.

    The Naming tab gained an "Attributes in names" checkbox group, the Extras folder combo plus
    name field (the name disabled outside "One folder", both grayed under Inline suffix, which
    files extras next to the film and no folder choice applies to), and the live preview:
    `naming.preview()` renders one example — a synthetic 4K/DTS-HD MA disc with a year, an
    edition, an id and a deleted-scene extra — rebuilt from the current widgets on every change.
    The first build's two unlabeled lines read as duplicates; the preview is now
    three labeled lines — **Folder / Movie / Extras** — the last showing where an extra really
    files: its category folder ("deleted scenes/…"), the style's single folder ("Extras/…"), or
    the inline suffix next to the film. The preview reads every tab's widgets through
    `settings()`, so the dialog draws it once all tabs exist. `tests/test_settings.py` and
    `tests/test_settings_dialog.py` cover the composition, the round trip, the invalid-value
    fallbacks, the pin/release cycle (untouched knobs hand back None; a style change releases
    pins and snaps the widgets to the new preset), and the preview following the knobs and the
    server style; the full suite passes and mypy is clean. The Windows check is the row below:
    change knobs, re-scan, watch the folder and filenames follow.

    **Same-day polish from the Windows pass.** Fixes: the preview became a caption/value
    grid (Folder / Movie / Extras rows) so every name starts at the same x — the single
    space-padded label never lined up in a proportional font, and the grid needed an explicit
    column stretch because it shared the width equally; extras grew a third style, **folder
    and suffix** (`BOTH`), so everything can file under one folder (Kodi's "Extras" or a custom
    name) while each file still carries its category suffix — the style combo's fourth entry,
    orthogonal to the folder choice; and the dialog's output field now seeds `DEFAULT_OUTPUT_FOLDER`
    like the main window's output row, because an empty field made OK reject the whole dialog —
    which is also why an edits session that hit the warning appeared to lose its naming knobs
    (nothing was ever accepted; a second session's OK is what saved). The follow-preset combo
    entries were reworded from "Follow the server preset" to name the selected server
    ("Jellyfin default", refreshed on a style change), and each group — attributes, label
    separator, extras — carries a Reset button back to the preset's values; a server-style
    change now resets every group, extras style included.

    **Tag placement and separators, from the servers' docs (2026-12-18).** The id tag now
    lands on the *file* too for Jellyfin and Kodi, not just the folder: Jellyfin's docs show it
    on both and require it on both when a folder holds multiple versions (the file must begin
    character-for-character with the folder name, id included), and Kodi's v21 wiki reads
    identifiers from folder or filename — its example carries both. Plex's docs file the id on
    the folder alone, so its file template stays id-free. Resolution and audio tags left the
    *folder* entirely — no server's docs name anything but title, year and id in a library
    folder — and gained a **separator choice**: hyphen (the default, the form all three servers'
    version-label examples use), dot (Kodi's media-flag style), square brackets or curly braces,
    the four shapes Jellyfin's multiple-versions rule documents (hyphen, dot, underscore and
    brackets) plus Plex's tag shape. The file template orders the labels edition first, then
    resolution, then audio — a chosen ordering; no server doc prescribes one,
    only that the label follows the prefix. The separator is a pin like the knobs (None follows
    the preset default); Plex's `{edition-…}` tag is metadata, not a label, and the separator
    never touches it. Jellyfin's file shape is now exactly its documented one:
    `Example Movie (1999) [tmdbid-603] - Director's Cut - 2160p`.
    Sources: jellyfin.org's movies and metadata-identifier pages, kodi.wiki's Naming video
    files/Movies page.

    **A name edit re-renders; it does not replace (2026-12-18).** Renaming the main
    feature's Name field used to make the edited text the whole output filename, dropping the
    style's year, id and any resolution/audio tags. An edited main feature now re-renders the
    preset's file template around the edit: `DiscAnalysis` keeps the `WorkInfo` it named from,
    and `naming.rename_proposal()` re-runs the proposal with the edit as the work title. An edit
    carrying the style's separator splits into title and version label
    (`naming.split_version_label`), so the year and id land right after the title and the file
    still begins with the folder's name — "Street Fighter - Theatrical Cut" re-renders as
    "Street Fighter (1994) [tmdbid-…] - Theatrical Cut", not "…- Theatrical Cut (1994)
    [tmdbid-…]" (found in testing; the mismatch breaks Jellyfin's multiple-versions rule); a typed
    label also replaces the work's own edition rather than doubling it. Extras edits stand as the
    whole name — extras never carried tags. A Movie-field rename re-parses an edited main feature
    the same way: the title part takes the new name, the typed label stands (below). The library
    folder stays as proposed: it identifies the work, and when a disc carries competing cuts the
    one folder must serve all of them, so a per-title edit must not move it. The edition also rides in the main feature's *internal*
    name now (`display_name`, hence the Name field and the MakeMKV title metadata) — "Movie -
    Extended" — gated by the edition knob and inert until the cut-selection work fills
    `WorkInfo.edition`.

    **The Movie field (2026-12-18).** A "Movie" row above the title tree carries the work's
    name over every title: the detected work title (the disc label when unidentified), editable.
    Editing it re-renders the analysis under the overridden title — the library folder follows, and
    so do the unnamed extras: an extra the catalog left unnamed takes the disc's authored title
    (the work's, or the volume label when unidentified) as its name — the same name the main
    feature gets initially, and what makemkvcon effectively reports on real discs, whose raw title
    names often read as the movie's — so a rename carries through to them (2026-12-18,
    superseding the earlier "Title N" call; "Title N" stands only when no authored title and no
    working name exist). The MakeMKV title number rides on the filename alone when those shared
    stems collide, never on the internal name. Named extras keep their catalog name. An edited
    main feature re-parses instead of standing aside: its text splits at the style's separator, the
    title part takes the new movie name and the typed label stands — "Street Fighter - Theatrical
    Cut" becomes "Street Fighter II - Theatrical Cut" (an edit carrying no label is all
    title, so the movie name replaces it). Kept-original rows keep their text. An empty field falls
    back to the detected title, the Name field's own convention. The rip re-renders first, so a
    field edit that never fired editingFinished still stands under the rip. This is also where a
    manual "which movie should this match" select will land its pick when that work starts.

    **Saving the settings re-renders the scan on screen (2026-12-18).** A scan's names used
    to stand under the style the scan proposed under until the next scan, even after Settings
    changed the preset or a knob. Accepting the dialog now re-renders at once when the resolved
    style changed (an output-folder-only edit changes nothing): the library folder, every row
    still standing at its proposal, and the rip's names re-run under the new style, with the
    Movie field's title as before — the Movie field's own re-render and the settings re-render
    share one path. Rows the user decided (edited extras, kept originals) keep their text; an
    edited main feature re-parses under the new separator like any rename. An analysis landing
    while the settings were mid-change (a scan under way) re-proposes under the current style
    before it reaches the field. Known edge: switching the separator between edits can drop a
    typed label, the re-parse only knowing the new style's opener.

    **Movie/release selection (2026-12-19).** The manual "which movie should this match" pick the
    Movie-field entry predicted has landed: the Movie row carries two combos beside the field —
    the match entries, and the releases on the matched page. The page combo appears whenever there
    is something to compare against the combined match: at least one DVDCompare page — even a lone
    one, the raw page result worth picking — or a TheDiscDB entry. The page combo leads with the
    combined match: the default matching that rolls the TheDiscDB precision layer and the
    DVDCompare funnel together for one best result.
    When the precision layer hit, its entry follows the combined one, so a disc TheDiscDB knows can
    be re-matched on its pairing alone (no film page); then come the DVDCompare candidate pages —
    found by a search that survives edition words in the disc's label: a full query that finds
    nothing (labels carry "Remastered" or "Extended Cut" that no page title contains) retries with
    the tail dropped one word at a time, keeping an edition-laden disc on its film's pages.
    The entries are four shapes of pick (`matcher.MatchSelection`): the combined match re-runs the
    full matching, TheDiscDB pairings dominant per title on a hit; a pinned page stands alone — the
    page fetched directly and paired with no search, no ranking and no precision layer, so the raw
    source result can be compared against the combined match (a page that no longer exists a
    none-match, the pick cited in the evidence); TheDiscDB re-matches on the pairing alone; and a
    release pick biases the combined match — the funnel re-runs with that release's listing chosen
    where the page lists it, while the runtime evidence still decides per title, so the combined
    result can settle on the same match whatever the bias. A release pick under a pinned page
    instead re-pairs against that release alone. The re-match reuses the
    scan's titles, the scan's TheDiscDB hit and the scan's own id — the hit riding on the worker
    across re-matches rather than on the last analysis, because a pinned-page result carries no
    precision of its own and reading it from there would erase the scan's hit after one pin — and
    the page combo's TheDiscDB entry fills from the same retained hit, so the entry survives a page
    pin (the pinned result stands alone, but the entry is the disc's hit) until a fresh scan clears
    it. `analyze_disc`'s `precision`
    parameter applies a given layer as-is and an empty one skips the lookup entirely, and `scan_id`
    keeps the identity the precision pairings are keyed by, so a fresh id would drop every pairing —
    so it is one page fetch, cached from the first analysis when the page was already fetched, plus
    local pairing, classification and naming; the new analysis lands through the same path as any
    scan's, re-seeding the Movie field and the rows. Display fixes sharpened the row: DVDCompare
    search titles already carry their year (and often their format), so the page label is the title
    as-is rather than appending a second year; the adapter collapses the irregular space/tab runs
    dvdcompare.net's HTML leaves in every text field, so the combo labels and the status text read
    evenly; the page combo's width cap doubled, the first cap proving too small for the entries,
    and the cap came off entirely — the page combo is the row's only stretch item now, uncapped, so
    it takes whatever width the window leaves and the row spans the window at any width; the
    release combo holds one fixed width, 360px — a little under the natural width of the longest
    mainstream release names — so it stops resizing with its contents across discs and matches,
    longer names ellipsizing in the closed combo and reading in full in the drop-down; the Movie
    field carries no cap — half the row's old field is plenty for a movie name — but keeps a floor,
    180px: a long page-combo title's size hint would otherwise starve it, the page combo yielding
    first; the row ends in no stretch, the page combo absorbing the row's whole leftover so the gap
    never lands between the Movie label and the field. The window stopped expanding on its own: the
    status line wraps, the page combo's floor keeps a long title from setting the window's minimum,
    and the tree's Name column stretches to whatever width the window leaves (the tree's minimum
    dropping to its four fixed columns, and the header's last-section stretch off — with it on,
    Size stretched too and the two columns split the leftover, halving the Name column), so long
    DVDCompare titles elide or wrap instead of setting a minimum the window grows to — remembering
    the user's window size across launches is a future change (roadmap). The summary line now leads with
    the named count — "X/X title(s) named, X/X paired" — because that is the number that answers
    "how many titles are named for us", the paired count trailing as the page-relative figure it
    is. A re-match's pick had to read as honored: the status line names what the scan matched — the
    page and release the titles stand under — beside the classified count and the folder. A DVDCompare
    page title's "AKA" alias chain shows in the combos in full, but the work name, the folder, the
    proposed names and the status line default to the page's own name — the part before the first
    alias (`matcher.first_title`) — leaving another name to the user, who picks it from the combos
    or types it into the Movie field. What the
    chain tests pin down (`ReleaseChainTests` in `tests/test_selection_wiring.py`, the real pipeline
    over local fakes): a release pick under the combined entry lands end to end — the re-run funnel
    prefers the chosen release, pairs against its listing, and the window stands under it — and when
    the TheDiscDB layer hit, its pairings replace every title's selected match under any bias, so
    the names, the match rows and the confidence stand as the precision layer's. That dominance in
    the combined match is by design: TheDiscDB paired the disc's own content exactly, so its record
    is the disc's identity and no DVDCompare release improves on it — which is exactly why a pinned
    page skips the layer: its raw result, names included, is what the user is comparing.
    `tests/test_matcher.py`'s manual-selection cases, `tests/test_analysis.py`'s
    selection/precision cases, `tests/test_worker_analyze.py`'s rematch cases and
    `tests/test_selection_wiring.py` cover the four pick shapes, the skipped lookups, the combined
    entry, the combos and — end to end over the real pipeline — a pick's re-render and the
    precision layer's dominance under a bias. A search for a title the catalog never returned is
    not part of this — the Movie field renames, it does not re-search (superseded by Manual
    search, 2026-12-20, below).

    **Runtime pairing tolerance (2026-12-19).** The pairing's runtime tolerance was a flat 120
    seconds — right for a two-hour feature, where two minutes is a rounding error, but it paired a
    23-second stub to a 94-second extra: 71 seconds of slack sat inside the bound while being more
    than three times the stub's own length. The Windows pass saw it on the 4K disc of a two-disc
    set: the page lists no playlists for the 4K disc and files the extras under the 1080p disc, so
    the scan pairs against whichever disc of the release fits its titles — by design, the extras
    being the same content and the evidence citing the disc — and the flat bound was forcing bad
    pairs across that listing. The tolerance is now also a fraction of the feature's own runtime
    (a quarter of it): a delta must sit within the absolute bound and within the fraction, so a
    short feature pairs only at a near length while a long feature keeps the old behaviour. The
    same guard covers the sibling rescue, so a stub is not rescued from a longer sibling feature
    either. `tests/test_matcher.py`'s runtime-ratio cases cover both paths.

    **Analysis progress (2026-12-19).** The catalog phase after a scan — the TheDiscDB lookup and
    the DVDCompare search and page fetches, seconds of paced requests — used to leave the window
    looking frozen between the scan landing and the analysis arriving. It now reports a stage line
    as it runs ("Checking TheDiscDB…", 'Searching DVDCompare for "…"…', "Fetching film page …"):
    `analyze_disc`'s `on_progress` and `match_disc`'s `report` carry them to the worker's new
    `analysis_progress` signal, which the window shows on the status label with the progress bar in
    its busy (indeterminate) state until the analysis lands or the operation ends. The scan's
    engine progress is untouched.

    **Grouping and the trailers prefix (2026-12-19).** The wide test's "Video Game Sequences"
    paired but did not group, and the unnamed trailers stood at the engine's name where the
    user's convention prepends "Trailers - " to all of them. The page's own headings now name
    their pieces: the DVDCompare adapter parses the image count out of the feature_type text and
    records the runtime-less heading a feature is listed under as `Feature.parent_title` (a
    timed or play-all parent's children carry none), `MatchCandidate` carries it to naming, and
    a feature under a heading is named "Heading - feature". Every trailer-classified title takes
    the "Trailers - " prefix in the heading's place — "Trailers - Example Movie", not
    "Bonus trailers for - Example Movie" — on the classification alone, so an unnamed trailer
    under the work's title takes it too. Both are settings in the Naming tab's new Grouping
    group, on by default: grouping is the new behaviour and flatten (the old bare names) the
    opt-out, and the trailers prefix sits beneath it, its check disabled while grouping is off.
    Unlike the attribute knobs they are app behaviour, not preset values — concrete bools on
    `AppSettings`, carried onto every resolved style, always standing in the decision log's
    naming settings (the schema stays 1; the keys are additive). Classification reads the same
    heading as a category fallback: a piece of a "Bonus trailers for" group is a trailer even
    when the piece itself says nothing, the feature_type still winning where both exist. The
    knobs join the re-render on settings change through the resolved style's equality. Smart
    grouping — analyzing names to create groups the page does not carry — is roadmap scope.

    Two follow-ups the same day. The "Trailers - " prefix drops the trailing "Trailer" the prefix
    already says — "Theatrical Trailer" stands as "Trailers - Theatrical", and a name that is
    nothing but the word as "Trailers" alone; the strip rides with the prefix, so a flattened
    name or a heading-grouped one keeps its word. And the Name field's candidate dropdown shows
    the grouped names, so a pick saves the grouped name and resolves its match — the grouping
    lives in one `apply_grouping` helper both the proposals and the dropdown call, and the
    dropdown re-seeds on the settings-change re-render, so toggling grouping updates it without
    a re-scan.

    Edition, for when the cut-selection work lands (2026-12-18): the edition matters most
    when a disc carries more than one cut — two more main features — and the knob ships inert
    until something fills `WorkInfo.edition`. Sources to investigate then: TheDiscDB's item
    data, TMDb, and dvdcompare-scraper — the latter likely needing another parser fix from us,
    since release-header and `Notes:` lines do not enter the model today (the known gaps above).
13. Real-disc validation and the coverage measurement.

    **The decision log built 2026-12-19** — the coverage measurement's data. `decision_log.py`
    appends one JSON record per rip to `decision-log.jsonl` beside `settings.json` (the portable
    build's `data/` folder, so the file travels with the app): the disc's match outcome (query,
    page, release, confidence, the TheDiscDB hit and how it was found, named/paired counts), the
    user's re-match pick and Movie-field override, the naming configuration behind the names (the
    preset plus only the knobs the user pinned), and one entry per title pairing what the pipeline
    proposed — classification, recommendation, confidence, selected match, evidence, proposed name
    and stem — against what the user finally chose: kept or dropped, the review session's name
    status and match resolution, the final name and the wired filename/folder.
    Nothing is sent anywhere and no credential enters a record; a write failure is reported on
    the message log and never sinks the rip. Records join to a scan by scan_id and re-ripping
    appends another, so the comparison reads as a tally: accepted-per-classification, keep→drop
    and skip→keep overrides, and picks that differ from the combined default.
    `tests/test_decision_log.py` covers the record's shape and the window's wiring.

    **The first wide test's observations (2026-12-19)** — from a full Street Fighter rip whose
    selects stand as the user would set them by hand: unnamed trailers of other films stand at the
    engine's name, where the user's convention prepends "Trailers - " to all of them; a commentary
    track the pipeline left unnamed went in by hand; the storyboards group paired to neither source
    — nothing in it carries a runtime, only image counts — and "Video Game Sequences" paired but
    did not group. The disc's correct DVDCompare release is the page's second, its "Extreme
    Edition", while release choice was the first American release on the page: positional, and
    edition-blind until something fills `WorkInfo.edition`, the gap above. Release choice now
    ranks the page's American releases by the pairing they place (the most titles at the closest
    runtimes, ties in page order), so an edition wins by its own listing's runtimes rather than by
    being known as an edition, and the record's evidence cites the comparison. The scraper exposes
    both groupings — one entry carrying two times, and a parent heading with children — through
    `Feature.children`, and the pairing folds children in; the image count reaches the model as
    `Feature.image_count`, parsed from that text without a scraper fork, and the chapter pass
    pairs a storyboard's title to its listing by chapter count (step 7); the parent heading
    reaches naming as `parent_title`, and the grouping setting names a feature after it with the
    trailers prefix beneath it (step 12).
    A renamed title now checks itself: a name decision that moves off the proposal is intent to
    keep.

    **The second round of fixes, from the decision log (2026-12-19)** — the ISO rip's log
    recorded eight manual corrections; four are pipeline gaps, each closed with the rule the
    correction stated. Cross-title double-booking (step 7): the disc's two 32-second titles
    both claimed one game feature, and a game feature and a deleted scene were each claimed
    once by the page's runtime and once by TheDiscDB's exact pairing — the per-page uniqueness
    stopped at the page, so matching now settles a dispute across the whole disc: TheDiscDB's
    exact pairing keeps the feature over a runtime guess, a closer runtime over a further one,
    the earlier title number a true tie. The loser drops its selection but keeps its candidates
    for the dropdown, and its evidence names the winner and why. Grouped preference (steps
    7/12): a TheDiscDB row naming a piece the page also lists under a heading selects the
    grouped candidate when grouping is on — the name carries its group with no dropdown pick —
    the flag threading from the naming style through `analyze_disc` into matching. Heading
    over prefix (step 12): the "Trailers - " prefix stands in for a trailers heading only; a
    trailer-classified piece under another heading keeps the heading's name. Label over item
    type (step 9): the TheDiscDB row's own words outrank its coarse item_type — an outtakes
    reel typed "Trailer" classifies as deleted scenes — scoped to precision-paired titles so a
    page feature's words alone type nothing.
    Re-reading the same log exposed one more gap (step 7): the mispaired 32-second title's
    hand-typed name was its true match — an image-only listing whose image count equals its
    chapter count — which never reached the dropdown, because the runtime's coincidental exact
    pairing hid the chapter evidence. A placed title now also sees the image-only features its
    chapter count fits, as candidates after the runtime's; the dispute fix releases this title,
    and its dropdown offers both the disputed feature and the chapter alternative.

    **The third round, from the Windows pass (2026-12-19)** — the chapter alternative reached
    the released title's dropdown, and two gaps remained. The title still arrived undecided:
    offering is right while a runtime pairing stands, but the dispute had voided this title's
    claim, and once identity settles the disputed feature the released title's exact chapter
    match is uncontested — it selects (step 7's fallback). And the outtakes reel still carried
    the "Trailers - " prefix: two titles of one 188-second runtime swapped the page's two
    same-runtime features, so the outtakes title's runtime pairing landed on a trailer-typed
    feature of another piece, and the page's feature_type — checked ahead of the row's label —
    typed a piece the title is not (step 9). A page feature now types a title only when it
    carries the selected evidence's own name; a displaced feature's words — type and heading
    alike — name nothing, and the row's label keywords and item_type fill in as before.

    **The fourth round, from the wide test's log (2026-12-19)** — the two 16-chapter titles both
    matched image-only listings exactly — 16 chapters against 16 images, each — and the chapter
    greedy's page-order tie placed them swapped, where the disc's own order flows through the
    page's groups and the corrections kept the flow. Two chapter-placed titles that tie at the
    same chapter fit now exchange placements when one title's immediate neighbors' matched
    headings sit under the feature the swap would give it and neither side's neighbors argue for
    keeping (step 7's group-flow swap); the exchanged titles' evidence cites the neighbors'
    groups.

    **Manual search (2026-12-20).** The Movie field renamed, it did not re-search, and Scan was
    the only way back to the catalog — but Scan rescans the disc and re-queries TheDiscDB too,
    for what is usually just a different search string. The field now doubles as the search
    input: the Search button at the Movie row's end — or Enter in the field — takes its text to
    DVDCompare afresh. A search reuses the scan's titles (the worker's `search()` slot, carrying
    the scan id like a re-match does): no disc rescan. The scan's TheDiscDB hit rides along when
    it found one; when it did not, the lookup re-runs and the typed title reaches TheDiscDB's
    title search (below). The search, the ranking, the pairing, the classification and the naming
    under it are what is new. An empty field re-runs the default matching: the query derives from
    the disc's label the way a scan's does. A fresh search brings fresh candidates, so the page
    pick does not survive it: the page combo stands at the combined entry again. A search that
    finds no work keeps its query in the Movie field for a corrected retry instead of the field
    falling back to the disc label; a detection ends the pending query, and a fresh scan drops it.

    The report that motivated it also exposed a gap in the search's own fallback: the tail drop
    stopped at two words, so an edition-laden label whose film's page answers only the bare title
    found nothing at all. It now drops one word at a time to a single word — with a remainder that
    is nothing but an article ("The") not searched, so the drop never spends a paced request on
    every page carrying the article. `tests/test_matcher.py`'s `SearchFallbackTests`,
    `tests/test_worker_analyze.py`'s `WorkerSearchTests` and `tests/test_selection_wiring.py`'s
    `SearchButtonTests` cover the shortened searches, the worker's carried query/hit/scan id, the
    refusals, the button and Enter, the reset pick and the kept query.

    **TheDiscDB title search (2026-12-20).** TheDiscDB lookups were content-addressed — a
    fingerprint hash, then a title-size probe — so a disc TheDiscDB did not know by content had
    no TheDiscDB identity at all, and a manual search's typed title never reached it. There is
    now a third path, and only a third: when both content paths find nothing, the disc's title
    searches TheDiscDB's item titles — `title: { contains }`, case-insensitive, capped at ten
    items — with the label-derived text at scan time and the typed text in a manual search. The
    tail-drop fallback DVDCompare's search uses now serves both: `discinfo.search_attempts`, with
    the label-to-query derivation beside it (`discinfo.derive_query`, moved out of the matcher
    into the layer both clients share, since TheDiscDB's client cannot import the matcher). A hit
    found this way is trusted on pairing alone: ≥2 titles paired on any evidence, or 1 on a
    single-title disc. The size path's stricter gate — ≥2 *exact byte-size* pairings — would make
    the path useless for exactly the disc it exists for: a re-rip's titles differ in size from
    the disc TheDiscDB recorded, so it pairs on duration±1s and a matching playlist instead, and
    a wrong disc cannot pair two titles that way. The typed text rides `analyze_disc(query=...)`
    into the lookup; a manual search with no scan hit re-runs the lookup — the fingerprint and
    size queries are cached from the scan, so the new wire traffic is the title search — and a
    hit the search finds rides the worker's `_last_precision` into later re-matches.
    `tests/test_catalog_thediscdb.py`'s `TitleSearchTests` cover the path order, the typed-text
    precedence, the tail drop and the gate.

    **Punctuation in search queries (2026-12-20).** The Gravity combo's labels — "Gravity:
    Special Edition" on one disc, "Gravity: Special Edition Bonus" on the other — failed to match
    on their own while a manual search for the bare "Gravity" worked: `label_key` keeps the colon
    (only `_`, `-` and `.` separate), and the tail drop splits on whitespace, so every attempt
    kept the punctuation glued to a word — "GRAVITY: SPECIAL EDITION" down to "GRAVITY:" — and a
    query carrying punctuation matches no TheDiscDB item title or DVDCompare page. Queries are
    now cleaned to clean words before the drop runs: apostrophes and quotes drop out and join the
    word they sat in ("TEST MOVIE'S CUT" → "TEST MOVIES CUT"), every other punctuation run
    collapses to a single space, an underscore is a word separator, and accented letters survive —
    a page title may legitimately carry one. A query of nothing but punctuation yields no
    attempts. The cleaning sits in `discinfo.search_attempts`, so both catalogs' searches and both
    derived and typed queries are cleaned alike; `tests/test_discinfo.py`'s `SearchAttemptsTests`
    and `DeriveQueryTests` plus the `SearchFallbackTests` and `TitleSearchTests` cases pin it.

## Cadence: chunks and Windows checkpoints

Agreed 2026-12-12. The work proceeds in small chunks so each one is tested before
the next starts:

1. A chunk is code + tests + mypy green, left as one coherent set of changes. Each
   chunk is committed manually (Claude drafts the commit message, never stages or commits).
2. After each chunk, it is stated explicitly whether it is ready to try on Windows
   and what to run. A chunk that changes no user-visible behaviour says so plainly;
   a chunk that can be exercised against a real disc lists the commands or the UI
   path. This replaces the single up-front "real-disc acceptance" gate in
   Verification item 4 with a checkpoint per chunk.
3. The next chunk does not start while a Windows-testable chunk awaits the user's
   result, unless the two share no code.

Windows checkpoints per step:

| Step | Ready to try on Windows? | How |
|---|---|---|
| 1 parsing helpers | logic only; unit tests cover it | — |
| 1 attribute survey | yes, anytime | `python scripts/dump_track_attrs.py "disc:0"` — confirms which attributes (SegmentsMap, SourceFileName, codec, channels, commentary flags) the engine really reports, which the facts model consumes |
| 1 facts model + adapter numerics | regression only: scan/rip behaviour must not change | run the app, scan a disc, rip one title |
| 3 catalog + DVDCompare | yes | `python scripts/dvdcompare_lookup.py "Title"` (or `--id N`) — confirms the site is reachable from DiscPilot's env, requests are paced, and the cache dir is writable; no disc needed |
| 4 classification | yes, via a diagnostic entry point | `python scripts/classify_disc.py "disc:0"` — scan a real disc, print assessments without the UI |
| 5 fingerprint + TheDiscDB | yes — fingerprinting is the key path to validate | `python scripts/thediscdb_lookup.py "D:\"` (or `--hash HEX`) against a real disc, plus one disc TheDiscDB does not know — confirms a real disc's content hash reaches TheDiscDB and the cache dir is writable |
| 6 naming | yes | `python scripts/name_disc.py "disc:0"` (or `--style kodi`) — proposed names per layout preset on a real scan; exercised on Linux 2026-12-14 over the Vanilla Sky Blu-ray folder rip |
| 7 matching funnel | yes | `python scripts/match_disc.py "disc:0"` (optionally a film-title query) — print the candidate pages, chosen release, and per-title pairing + confidence for a real disc; exercised on Linux 2026-12-14 over the Vanilla Sky folder rips; confirmed on Linux and Windows 2026-12-14 |
| 8 precision + combos | yes | same script over a combo pack — the Vanilla Sky 4K + Blu-ray rips are the standing case; the script also runs the TheDiscDB layer and shows the precision pairing per title: `file:` sources fingerprint themselves, a `disc:` source fingerprints `--fingerprint "D:\"` (or its Linux mount point), and only a source with no folder falls back to title sizes. The precision half confirmed on a real Windows drive 2026-12-14, both methods. The cross-fill and group-split halves need no new command — run the same two and read the evidence. On the Blu-ray rip the merged Photo Gallery + intro entry now splits: the evidence carries "grouped feature 'Photo Gallery with Audio Introduction …' split into 2 piece(s) from disc 1 of the Warner release", the gallery title pairs ~2s off and the intro ~8s off (the feature column shows "Photo Gallery" and "Optional introduction …"), and "Trailers" — no runtime-bearing sibling on the page — stays unfilled with no split cited; everything else matches the precision half. On the 4K rip the page's siblings carry only null-runtime copies of the group, so the run is unchanged from the precision half. The sibling rescue adds no line to either real run — verified 2026-12-14 by stripping the grouped entry from the cached page and re-running: the rescue then pairs the same two titles from the Warner release at the same deltas, and the deleted-scene playlists keep no match |
| 9 classification v2 | yes | `python scripts/classify_disc.py "disc:0"` — now shows catalog-driven categories, not just main-feature |
| 10a worker `analyze()` | yes | scan a disc — the message log shows a one-line match/classify summary (no UI surfacing yet); the chain under it was exercised on Linux 2026-12-16 over the Vanilla Sky folder rip, the worker path itself awaits Windows |
| 10b read-only surfacing | yes | run the app, scan a disc, select a title — the details pane shows Classification, Recommendation, Confidence, Match, Proposed name and Proposed filename under the scan's facts; nothing is editable and no name or check state changes |
| 11 review in the Name field | yes | run the app, scan a disc — the Name column shows the proposed names; click one to edit it, and a multi-candidate title's editor offers a dropdown of the ranked match labels with their runtimes ("Credits (0:56)") — picking one saves the label without the runtime suffix — unnamed TheDiscDB pairings left out; keep/review titles arrive checked and skip-recommended ones arrive unchecked; then rip and confirm the files carry the names the field showed |
| 12 settings + rip wiring | yes — the acceptance milestone (built 2026-12-17, simplified 2026-12-18, awaiting the Windows pass) | full scan → review in the field → rip, with the settings dialog on Windows/MakeMKV 1.18.4: open Settings…, change the server style — with a scan on screen the library folder in the status line and the "Output path" rows follow the new preset at once, no re-scan (built 2026-12-18), and the rip files under it; rename the main feature's Name — the "Output path" keeps the year and id right after the title while the library folder stays put, including when the edit carries a separator label ("Movie - Theatrical Cut" lands the label after the id, so the file still begins with the folder's name); edit the Movie field — the status line's folder, the "Output path" rows and the Names of the untouched main feature and the unnamed extras follow the new title, an edited main feature's row keeping its typed label under the new name ("… - Theatrical Cut" stands after the rename) while edited extras and kept-original rows keep their text; rip the same disc a second time over the same output folder — the second rip asks before overwriting (the count and the first few filenames appear; Yes replaces them, No cancels); then confirm the settings survive a restart |
| 12 naming customization | yes (built 2026-12-18) | Settings… → Naming: toggle the attribute checkboxes, pick a label separator (hyphen/dot/brackets/braces) and the Extras folder choice (including "Folder and suffix") and watch the three aligned preview rows change with them; open Settings with no output folder picked and confirm OK accepts (the field seeds the default); with a scan on screen, accept — the library folder and rows re-render at once under the new knobs (no re-scan): the folder stays year+id only while the file names carry them (resolution/audio tags appear only when checked), and the rip files under the new layout; switch the server style and confirm the id-tag format, separator and knobs follow the preset; confirm the pins survive a restart |
| 12 selection + progress | yes (built 2026-12-19) | scan a disc — during the analysis the status line reports each lookup stage ("Checking TheDiscDB…", the DVDCompare search, each page fetch) with the progress bar busy instead of sitting still, and the message log's summary line leads with how many titles were named; the Movie row's page combo leads with the combined match — the default matching rolling TheDiscDB and the DVDCompare funnel into one best result — then the TheDiscDB entry (on a hit) and the candidate pages — shown whenever there is a page or TheDiscDB entry to compare against the combined match, a lone page included — each page label showing its year once, and the release combo stays for the combined and pinned matches — pick an entry and the re-match re-runs on it: a pinned page lands on that page's raw result alone (no precision layer riding on top, so the raw source result compares against the combined match), TheDiscDB lands on its pairing alone, and a release pick under the combined entry biases the funnel toward that release with the runtime evidence still deciding — the status line and the log name what the scan matched, and the titles, the Movie field, the library folder and the names re-render under it, and the rip files under it. What a release pick does not change when TheDiscDB hit under the combined match: the names come from the precision pairing and stand across releases — the pick shows in the status line, the log and the combo's position, not in the names. A page title's AKA alias chain shows in the combos in full, but the work name, folder, proposed names and status line default to the page's own name. The Movie row spans the window — the page combo its uncapped stretch item — and the Movie field keeps a floor so a long page title cannot starve it, the TheDiscDB dropdown entry survives a page pin — the scan's hit rides the worker across re-matches — until a fresh scan, and the runtime pairing tolerance is also a quarter of the feature's own length, so a short stub never bridges to a longer extra |
| 13 decision log | yes (built 2026-12-19) | scan a disc, review in the field, rip — `decision-log.jsonl` appears beside `settings.json` (the portable build's `data/` next to the executable), one JSON line per rip carrying the match, the pick and every title's proposal against its kept/edited/dropped final state; edit a main feature's Name to a bare title and rip — the record shows the edit standing (the rip's re-render used to reset it to the proposal); rip a second time and confirm a second line appends |
| Wide-test fixes: grouping, chapters, precision | yes (built 2026-12-19) | re-rip the Street Fighter ISO — the storyboards group's titles pair by chapter count (the evidence cites the image count), the trailers take "Trailers - " prefixes and the other headings name their features ("Heading - feature"), with Settings… → Naming → Grouping toggling grouping (flatten the opt-out) and the trailers prefix beneath it; the prefix drops the redundant trailing "Trailer" (a trailer named only "Trailer" stands as "Trailers" alone) while a flattened or heading-grouped name keeps its word, and the Name field's dropdown shows the grouped names — a pick saves the grouped name and resolves its match — re-seeding when grouping toggles, no re-scan; the combined match keeps the name DVDCompare gave a title TheDiscDB pairs to an unnamed row — the short extra that showed "unnamed" on the combined match now shows its page name — and the decision log's naming settings carry the two grouping keys |
| Wide-test fixes round two: disputes and grouping | yes (built 2026-12-19) | re-rip the Street Fighter ISO — the disputes land on the titles the corrections kept: the game feature TheDiscDB paired exactly arrives grouped ("2 video games sequences - …") with no dropdown pick, the mispaired 32-second title arrives matched to its true match — the image-only listing its chapter count equals — the disputed feature still among its candidates, and the deleted scene the exact pairing names keeps it while the page's runtime claim is released; the piece under "Archives" keeps the heading's name instead of a "Trailers - " prefix; the outtakes reel classifies as deleted scenes and names plainly |
| Wide-test fixes round four: group flow | yes (built 2026-12-19) | re-rip the Street Fighter ISO — the two 16-chapter titles arrive on the listings the corrections kept: the mid-archives title on Trading Cards ("Archives - Trading Cards") and the storyboard title on Boardroom ("2 storyboard sequences - Boardroom"), the evidence citing the neighboring titles' groups; the rest of the disc unchanged |
| Manual search | yes (built 2026-12-20) | scan a disc — type a title into the Movie field and press Enter (or click Search at the row's end): the disc is not rescanned and a TheDiscDB hit the scan found rides along, the status line reports the search and each page fetch, and the titles, names, library folder and combos re-render under the new match with the page combo back at the combined entry; empty the field and search — the default matching re-runs on the label-derived query; search a title the catalog does not know — the query stays in the field for a corrected retry while the rows fall back to the scan alone; an edition-laden label that matches nothing under the two-word floor now reaches its film's bare title on its own |
| TheDiscDB title search | yes (built 2026-12-20) | scan a disc TheDiscDB does not know by fingerprint or size — a re-rip, say — the lookup now falls through to a title search on the disc's label: when the titles pair enough the evidence carries "TheDiscDB title hit: …" and the names follow the pairing; then with a scan whose TheDiscDB lookup missed, search a typed title — the typed text reaches TheDiscDB's title search, and a hit found that way still rides when a page is pinned afterwards |
| Punctuation in search queries | yes (built 2026-12-20) | scan the Gravity combo — the labels carry colons ("Gravity: Special Edition", "Gravity: Special Edition Bonus") and now match on their own without a manual search: the search's queries are cleaned to words first, so the tail drop reaches the film's bare title; also type a punctuated title into the Movie field — the cleaning applies to typed text alike |
| No main feature on a placed bonus disc | yes (built 2026-12-20) | re-scan the Gravity bonus disc — the 41-minute documentary arrives as an extra named from its exact match ("Looking to the Stars: The Evolution of Space Films" under Extras) instead of a "Gravity" main-feature proposal; the film disc is unchanged |
| MainMovie pairing is the classification | yes (built 2026-12-20) | re-scan the film disc the rip log came from — the MainMovie-paired playlist arrives as the kept main feature (high confidence, the pairing cited) even though the chosen release's disc carries no film marker and a longer unpaired title sits beside it, the interactive cut stays a named review extra under Extras, and the library folder no longer sits over a disc whose segments ate its own main feature |
| Bracketed cuts reformat to the style's label | yes (built 2026-12-20) | re-scan a disc whose catalog names carry brackets — a named extra arrives as "Movie - Theatrical Cut" (the style's separator, per the Naming settings) instead of "Movie (Theatrical Cut)", the main feature's proposal carries the cut its matched label names in the same version-label slot (Name field and file's tag read "Movie - Theatrical Cut" while the library folder stays the work's name), a work's own edition replaces the matched cut rather than doubling it, the Name field's dropdown shows the same form and a pick saves it, and a bare-year bracket stands as the catalog wrote it |

All checkpoints through 2026-12-20 passed the Windows pass; the table stands as the
record of what each one exercised.