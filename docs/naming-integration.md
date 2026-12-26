# Integrated naming and disc analysis

Status: proposed internal design. The GUI owns this behavior; no naming logic
is delegated to ShelfRip or Riplex at runtime.

## Ownership

The new GUI will implement its own pipeline for interpreting disc contents,
matching titles to known releases or episodes, recommending title selection,
and generating names and output paths. ShelfRip and Riplex are references for
useful behaviors and algorithms, not APIs that the GUI will call to set names.

An optional external library or service may supply catalog data. For example,
the `dvdcompare-scraper` dependency used by Riplex is a candidate to evaluate
for retrieving disc/release descriptions. That would be a **data source** only:
the GUI's own code would match that data to MakeMKV titles and decide what to
call and select.

Do not make either existing application a runtime dependency. If source code is
ever reused, first review its license and preserve applicable notices.

## Internal pipeline

```text
MakeMKV scan
    |
    v
Normalize disc and title facts
    |
    +---- optional catalog lookup (e.g. DVDCompare data)
    |
    v
Release / episode matching
    |
    v
Internal title classification and selection recommendations
    |
    v
Internal naming and output-path rules
    |
    v
User review and edits
    |
    v
Final RipPlan -> engine adapter -> one selected-title rip job
```

Keep the steps independently testable, but do not build a generic plugin
framework before there are multiple actual catalog integrations. The initial
implementation can use direct internal functions and one concrete data-source
adapter if that source is selected.

### 1. Normalize MakeMKV facts

The engine adapter supplies app-owned models. Preserve source values and make
missing data explicit:

```text
DiscFacts
  scan_id
  source_kind
  disc_label
  disc_type
  disc_fingerprint (optional; only when a reliable source exists)
  titles[]

TitleFacts
  scan_local_key
  make_mkv_number
  original_name
  duration_seconds
  size_bytes
  chapter_count
  source_file / playlist / segment_map (when available)
  video facts
  audio_tracks[]
  subtitle_tracks[]
```

Track facts should be structured (type, language, codec, channels, commentary
when known), rather than represented only as a formatted string. Keep original
engine values alongside normalized values for diagnostics and future matching.

`original_name` is the title's working name. When the disc authors one, it is the
title's comment (ap_iaComment) — except for the main feature, which keeps the
disc's name. Catalog matching overwrites working names later; until then a
comment beats a name that is just the disc label repeated, especially when no
match is found.

Overwriting means the matched content's own name: an extra named by its catalog
match takes that name over the working name, because an authored name is often a
filename fragment where the catalog's is the content's. A catalog name's trailing
bracket names the cut it carries ("Movie (Theatrical Cut)"); the proposal takes
it in the style's version-label form ("Movie - Theatrical Cut" under the hyphen
style) rather than in the catalog's brackets. The main feature takes the work's
title, but the cut in its matched label fills the same version-label slot: the
proposal reads "Movie - Theatrical Cut" in the Name field and the file's tag,
while the library folder stays the work's name. That is the slot an edited name's
typed label fills, so a typed label replaces the matched cut rather than doubling
it. A match that names
nothing — a TheDiscDB row carrying no description — does not overwrite anything;
its placeholder identifies a row, not content, and the working name stands.

### 2. Retrieve optional catalog data

Catalog access is optional and separate from naming rules. A data-source
adapter, if needed, should return structured release/disc entries and explicit
errors. It should not mutate MakeMKV state or make the final selection.

Before choosing `dvdcompare-scraper`, evaluate:

- Whether its release and title data cover the user's discs and desired extras.
- Whether its API is stable and usable without importing Riplex.
- Network, caching, and offline behavior.
- Its dependencies, license, and redistribution requirements.

If no source is configured or a lookup fails, preserve the original MakeMKV
facts and keep manual naming usable. Report lookup failures clearly; do not
silently treat missing catalog data as a confident match.

### 3. Match and classify titles

The GUI's own matcher should use the strongest available evidence first:

1. Disc identity plus a catalog-specific title/segment identity.
2. Playlist, source-file, or segment-map match.
3. A combination of track signature, duration, size, chapters, and video facts.
4. Runtime-only fallback, marked ambiguous and requiring review.

Classify titles using the application's own rules, informed by useful behavior
observed in ShelfRip and Riplex. Examples of possible categories include main
feature, alternate cut, episode, extra, duplicate, and likely clutter. The
categories and their actual rules should be agreed before implementation.

Never use MakeMKV title number alone as a durable identity. It is useful within
one scan, but title numbering/order can change across scans, engine versions,
and source types. If several matches are plausible, keep them unresolved for
the user instead of silently choosing one.

Represent analysis as internal results, for example:

```text
TitleAssessment
  scan_local_key
  classification
  match_candidates[]
  selected_match (optional)
  selection_recommendation (keep / skip / review)
  confidence (optional)
  evidence[]
```

Selection recommendation and name are separate decisions: a confidently named
extra may still be recommended for Skip, and a title can be worth ripping even
when its name is unknown.

Two user preferences shape the recommendations. The cut preference decides
which cut is preferred when a disc carries several: cuts that don't match the
preference move to review, so no wanted cut is silently dropped.
The play-all mode decides between a play-all and its parts. Automatic (the
default) uses the short-play-all threshold: a play-all whose segments are named
by neither disc nor catalog is selected at any length; with named segments, a
play-all at or below the threshold is selected while its parts are
left unselected, and above it the named parts are selected and the play-all
waits. The other modes ignore the threshold and always select both, only the
play-all, or only the parts.

### 4. Generate names and paths

Internal naming rules convert the chosen work/release, title classification,
and user preferences into a proposal:

```text
NameProposal
  scan_local_key
  display_name
  filename_stem
  category
  output_subfolder (optional)
  evidence[]
```

Keep MakeMKV's title `Name` and the output filename distinct. Setting `Name`
may make MakeMKV rebuild its default filename; if an explicit filename is
needed, apply the title name first and the filename override afterwards. Verify
that sequence against real MakeMKV before relying on it.

Keep media-server conventions in the GUI's own naming rules. Do not select
Plex/Jellyfin/Emby/Kodi behavior until the user decides which layouts and extras
conventions to support.

### 5. Review and build the rip plan

Before ripping, show each title's original name, proposed name and filename,
classification, selection recommendation, and match evidence. Allow the user
to:

- Accept or edit the name and output path.
- Keep the original MakeMKV name.
- Select or deselect independently of the naming decision.
- Resolve an ambiguous match or leave it unknown.

Keep edits attached to the current scan. Persisting overrides across scans
requires a reliable disc/title identity and should be a later feature; never
reapply an override solely because a title number matches.

The final `RipPlan` contains only reviewed values: selected scan-local title
keys, final MakeMKV names and filenames, destination, supported profile, and
validation results.

## Filename safety

Validate the final filename before calling the engine:

- Reject empty names, path separators, control characters, and Windows-invalid
  filename characters.
- Handle reserved device names and trailing spaces/dots.
- Detect collisions case-insensitively within the output folder.
- Show the complete proposed output path and check for existing files.
- Confirm before overwriting existing outputs: the rip asks once when files already sit at a destination — the count plus up to five filenames — and replaces them on Yes. Filenames dedupe by MakeMKV title number within a folder.

If MakeMKV rejects or changes a filename, report the engine's actual value or
error. Do not show the proposal as though it was applied successfully.

## Tests and reference projects

Test the internal rules without network access using small, committed disc and
title fixtures. Include ambiguous matches, absent catalog data, alternate
cuts, episode/extra classification, and filename collisions. Add source-adapter
tests separately if an external metadata library is chosen.

Study ShelfRip and Riplex for behaviors worth adopting, then implement the
selected behavior in this GUI's own modules and tests. Do not depend on their
screens, storage layout, or app entry points. Treat their code licenses and
third-party dependencies separately if source code is reused.
