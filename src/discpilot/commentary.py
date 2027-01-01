"""Commentary identification: which track of a title is the commentary — an audio track, or a
text commentary riding a subtitle — and what to call it.

A commentary is an audio track of a title, not a title of its own (docs/auto-naming-plan.md), and
a MakeMKV scan rarely says so: the engine's commentary flag is often absent in practice, and
commentary tracks carry the disc's generic track names. The identification is best-effort, in
tiers, each resting on a different signal — the first tier that fires wins:

1. The engine's own word: a track carrying the DirectorsComments/AlternateDirectorsComments flag,
   or a name saying "commentary". The label is the catalog's when it has one.
2. The page's word plus position: a matched feature whose commentary note the parenthetical strip
   left behind puts the commentary on the title's second audio track — an extra that carries a
   commentary carries two, and the commentary is the second.
3. The release's word plus the soundtrack list: commentary entries scoped to the ripped disc on
   the main feature — the section's, which states no discs, plus the matched disc's own — and
   scoped to the title they belong: a timed entry states the runtime of the title it rides, so an
   extra's timed commentary never counts against the main feature's tracks, and an untimed entry
   is the film's. They are deconflicted against the page's Soundtrack(s) section. The section
   lists the feature's audio tracks; the disc's unexplained leftovers are what the commentaries
   could be, stereo winning among multichannel listings. Leftovers outnumbering the entries are
   surplus main audio the page did not list, and the stereo leftovers win. The entries pair with
   the leftovers in track order — a page listing several commentaries has several to fill, and a
   count mismatch stands down.
4. Position alone: an extra with exactly two real audio tracks and no word from the catalog either
   way. The weakest signal, and it carries no label: the page names nothing.

A derived stream never qualifies as a track in its own right — a DTS core belongs to its DTS-HD
parent — so every tier counts the title's real tracks only.

A text commentary — an entry whose phrasing says so — is a subtitle track, not audio. An entry
naming one puts it on the main feature's last real English subtitle, the one position the few
discs seen carry it on; it rides alongside the audio identifications rather than replacing them, and
several entries leave the order unstated, so the rule stands down. A disc holding several main
features and an entry stating a cut in a parenthetical rides only the feature whose names carry
that cut's word — the cuts each carry their own commentary.

Tier 3 is what the soundtrack section exists for; without a usable list it stands down rather
than guess. Duplicates and clutter take no shape-based identification: a duplicate's extra track
is as likely a copy artifact as a commentary.
"""

import re
from dataclasses import dataclass
from typing import Dict, Optional, Sequence, Tuple

from .catalog.base import Feature
from .classify import CLUTTER, DUPLICATE, MAIN_FEATURE, TitleAssessment
from .discinfo import DiscFacts, TitleFacts, TrackFacts
from .matcher import CUT_WORDS, DiscMatch, name_tokens, resolve_disc_format
from .soundtrack import ListedTrack, base_language, explained, listed_tracks

# The signal an identification rests on, human-readable for the review UI and the tests.
BASIS_FLAG = "engine commentary flag"
BASIS_NAME = "track name"
BASIS_FEATURE_NOTE = "feature note"
BASIS_RELEASE_COMMENTARY = "release commentary"
BASIS_SHAPE = "two-track shape"


@dataclass(frozen=True)
class CommentaryIdentification:
    """One track identified as a commentary: its engine track number within the title (track
    numbers run across kinds, so a subtitle's number never collides with an audio track's), the
    catalog's label for it (None when the page names no commentary), the signal that carried the
    identification, and whether the commentary is a text commentary riding a subtitle track."""

    track_number: int
    label: Optional[str]
    basis: str
    text: bool = False


def entries_for_title(entries: Sequence[Feature], title: TitleFacts) -> Tuple[Feature, ...]:
    """The stated commentary entries that belong to one title: a timed entry states the runtime of
    the title it rides, so it belongs to the title whose duration is exactly that — the placement
    signal's own — and an untimed entry states no title and rides the main feature, the film's
    commentary being the release's default. A timed entry whose runtime matches no title on the
    disc belongs to no title here."""
    return tuple(
        entry
        for entry in entries
        if entry.runtime_seconds is None or entry.runtime_seconds == title.duration_seconds
    )


# -- the identification rules -------------------------------------------------------------------------


def _release_identification(
    audio: Sequence[TrackFacts], entries: Sequence[str], listed: Sequence[ListedTrack]
) -> Tuple[CommentaryIdentification, ...]:
    """The main feature's commentaries among its audio tracks: the ones the soundtrack list does
    not explain are the candidates, stereo wins among multichannel listings, and the release's
    entries pair with them in track order — a page that lists several commentaries has several
    unexplained tracks to fill them out. Leftovers outnumbering the entries are surplus main audio
    the page did not list, and the stereo leftovers win. A count mismatch, or no usable list, is
    a guess rather than an identification."""
    if not listed:
        return ()
    candidates = [track for track in audio if not track.derived and not explained(track, listed)]
    if len(candidates) > 1 and not any(entry.channels == 2 for entry in listed):
        stereo = [track for track in candidates if track.channels == 2]
        if len(stereo) == 1:
            candidates = stereo
    if len(candidates) > len(entries):
        # Commentaries are stereo: when the unexplained leftovers outnumber the entries, the
        # surplus is main audio the page did not list — a secondary DD 5.1 under a TrueHD 7.1
        # listing, say — and the stereo leftovers are the commentaries.
        stereo = [track for track in candidates if track.channels == 2]
        if len(stereo) == len(entries):
            candidates = stereo
    if len(candidates) != len(entries):
        return ()
    return tuple(
        CommentaryIdentification(track.number, entry, BASIS_RELEASE_COMMENTARY)
        for track, entry in zip(candidates, entries)
    )


def _engine_label(assessment: TitleAssessment, entries: Sequence[str]) -> Optional[str]:
    """The label for an engine-word identification: the feature's note, or a stated entry on the
    main feature, when the catalog has one."""
    if assessment.commentary:
        return assessment.commentary
    if assessment.classification == MAIN_FEATURE and entries:
        return entries[0]
    return None


def _is_text_commentary(entry: str) -> bool:
    """Whether a release's commentary entry states a text commentary: the page's phrasing leads
    with the word "Text" ("Text Commentary by …"), and the entry rides a subtitle track."""
    return "text commentary" in entry.casefold()


_CUT_QUALIFIER = re.compile(r"\(([^)]*)\)")


def _cut_word(entry: str) -> Optional[str]:
    """The cut a parenthetical commentary entry names — "Theatrical Cut", "Theatrical Version",
    "Special Edition" — as its distinctive word, or None when it states no cut or several. "Cut",
    "version" and "edition" say the same thing under different names, and none alone says which
    cut."""
    match = _CUT_QUALIFIER.search(entry)
    if match is None:
        return None
    words = name_tokens(match.group(1)) - CUT_WORDS
    return next(iter(words)) if len(words) == 1 else None


def _text_identification(
    title: TitleFacts, assessment: TitleAssessment, text_entries: Sequence[str], main_features: int
) -> Tuple[CommentaryIdentification, ...]:
    """A text commentary is a subtitle track, not audio: the release's entry names it, and the
    position is the main feature's last real English subtitle — a derived forced variant is a copy
    of its parent, not a track of its own, and the UI nests it under that parent where no label
    would ever show. Several entries leave the order unstated, and a title carrying no real
    English subtitle leaves nothing to place, so both stand down rather than guess. A disc holding
    several main features and an entry stating a cut in a parenthetical rides only the feature
    whose names carry that cut's word — the cuts each carry their own commentary, and the wrong
    feature is a wrong label on a real track."""
    if assessment.classification != MAIN_FEATURE or len(text_entries) != 1:
        return ()
    if main_features > 1:
        cut = _cut_word(text_entries[0])
        label = assessment.selected_match.label if assessment.selected_match is not None else ""
        if cut is not None and cut not in name_tokens(label):
            return ()
    english = [
        track
        for track in title.subtitle_tracks
        if not track.derived and base_language(track.language.strip().casefold()) == "english"
    ]
    if not english:
        return ()
    return (
        CommentaryIdentification(english[-1].number, text_entries[0], BASIS_RELEASE_COMMENTARY, text=True),
    )


def _identify_title(
    title: TitleFacts,
    assessment: TitleAssessment,
    entries: Sequence[str],
    text_entries: Sequence[str],
    listed: Optional[Sequence[ListedTrack]],
    main_features: int,
) -> Tuple[CommentaryIdentification, ...]:
    audio = list(title.audio_tracks)
    # A derived core is a copy of its parent track, not a track of its own: the positional tiers
    # count the real tracks only, or a DTS-HD MA extra with a derived core reads as two tracks.
    real = [track for track in audio if not track.derived]
    identified: Tuple[CommentaryIdentification, ...] = ()
    # Tier 1: the engine's own word — a commentary flag, or a name saying commentary.
    flagged = [track for track in audio if track.commentary or "commentary" in track.name.casefold()]
    if flagged:
        label = _engine_label(assessment, entries)
        identified = tuple(
            CommentaryIdentification(
                track.number, label, BASIS_FLAG if track.commentary else BASIS_NAME
            )
            for track in flagged
        )
    # Tier 2: the page's word plus position, on a title that is not the main feature — the note's
    # title carries two audio tracks when it carries a commentary, and the commentary is the
    # second. The main feature's commentary is deconflicted in tier 3, not assumed second.
    elif assessment.commentary and assessment.classification != MAIN_FEATURE and len(real) >= 2:
        identified = (
            CommentaryIdentification(real[1].number, assessment.commentary, BASIS_FEATURE_NOTE),
        )
    # Tier 3: the release's word plus the soundtrack list, on the main feature.
    elif assessment.classification == MAIN_FEATURE and entries and listed is not None:
        identified = _release_identification(audio, entries, listed)
    # Tier 4: position alone, on an extra the catalog said nothing about either way.
    elif assessment.classification not in (MAIN_FEATURE, DUPLICATE, CLUTTER) and len(real) == 2:
        identified = (CommentaryIdentification(real[1].number, None, BASIS_SHAPE),)
    return identified + _text_identification(title, assessment, text_entries, main_features)


def identify_commentaries(
    disc: DiscFacts,
    match: Optional[DiscMatch],
    assessments: Sequence[TitleAssessment],
) -> Dict[str, Tuple[CommentaryIdentification, ...]]:
    """The commentary identifications for one disc's titles, keyed by scan_local_key; a title the
    rules identified no commentary track on is absent. The rules rest on the scan alone when the
    catalog is absent: engine flags and the two-track shape still identify, only unlabeled."""
    release = match.release if match is not None else None
    matched = match.disc if match is not None else None
    # Scoped to the ripped disc: the section's entries state no discs, the matched disc's own
    # entries state that disc alone — a sibling disc's commentary is not on this disc.
    stated = tuple(
        feature
        for features in (
            release.commentaries if release is not None else (),
            matched.commentaries if matched is not None else (),
        )
        for feature in features
        if feature.title
    )
    # A text commentary rides a subtitle track, not audio: the audio tiers never see its entry,
    # and the text rule never sees an audio one.
    entries = tuple(entry for entry in stated if not _is_text_commentary(entry.title))
    text_entries = tuple(entry for entry in stated if _is_text_commentary(entry.title))
    # Layer-filtered like the audio pairing's: another layer's line explains no track of this disc,
    # commentary candidate among them.
    listed = listed_tracks(release, layer=resolve_disc_format(disc, None))
    by_key = {assessment.scan_local_key: assessment for assessment in assessments}
    main_features = sum(1 for assessment in assessments if assessment.classification == MAIN_FEATURE)
    found: Dict[str, Tuple[CommentaryIdentification, ...]] = {}
    for title in disc.titles:
        assessment = by_key.get(title.scan_local_key)
        if assessment is None:
            continue
        # The entries scoped to this title: only the main feature's tiers read them, and an extra's
        # timed entry belongs to the extra's title, never to the film's count.
        own = entries_for_title(entries, title)
        own_text = entries_for_title(text_entries, title)
        identifications = _identify_title(
            title,
            assessment,
            tuple(entry.title for entry in own),
            tuple(entry.title for entry in own_text),
            listed,
            main_features,
        )
        if identifications:
            found[title.scan_local_key] = identifications
    return found