"""The data shapes and interface every catalog source presents to the rest of the app.

DVDCompare drives lookups, but the matching layer must not care which source answered: every source
returns these models and raises these errors, and no source makes the final selection
(docs/naming-integration.md). The shapes mirror the dvdcompare-scraper data model
(FilmComparison -> Release -> Disc -> Feature) rather than inventing app-specific episode/extra
types, and they are frozen copies, so nothing downstream can mutate what a source returned.
"""

from dataclasses import dataclass
from typing import Optional, Protocol, Tuple


class CatalogError(Exception):
    """A catalog lookup could not be completed."""


class CatalogMiss(CatalogError):
    """The source answered, and has nothing for what was asked.

    A miss is data, not failure: the disc simply is not in this catalog, and the pipeline falls
    back to scan-only heuristics.
    """


class CatalogUnavailable(CatalogError):
    """The source could not be reached, or answered with an error.

    Unavailable is not a miss: report it clearly, and never present the absence of data as a
    confident match (docs/naming-integration.md).
    """


@dataclass(frozen=True)
class SearchResult:
    """One candidate film page from a catalog search."""

    title: str
    url: str
    film_id: Optional[int] = None
    year: Optional[int] = None
    disc_format: Optional[str] = None


@dataclass(frozen=True)
class Feature:
    """One piece of content listed on a disc — a film, an extra, or a group heading.

    `children` carries grouped content (play-all collections, episode groups); `pointer_fid` marks
    a bonus whose real home is a different film page; `is_play_all` marks an item the page flags
    with a Play All function — a group heading often carries no runtime of its own. `image_count`
    is the number of images an image-only listing carries
    (storyboards, galleries), parsed from the feature_type text; `parent_title` names the heading
    a feature is listed under, so a child can be named after its group. A "+"-joined runtime —
    one entry whose parts the disc carries as separate titles — arrives in `runtime_parts_seconds`,
    with `runtime_seconds` left `None` then. A commentary note — a parenthetical "(with optional
    commentary by …)", or the free "with … commentary …" statement the name carries — is an audio
    fact, not part of the name: the source layer strips it from the title or the feature_type text
    and carries it in `commentary`, stated as DiscPilot states commentary — leading fillers gone,
    the phrase starting "Commentary …".
    """

    title: str
    runtime_seconds: Optional[int] = None
    runtime_parts_seconds: Tuple[int, ...] = ()
    feature_type: Optional[str] = None
    image_count: Optional[int] = None
    year: Optional[int] = None
    technical_notes: Optional[str] = None
    is_play_all: bool = False
    parent_title: Optional[str] = None
    commentary: Optional[str] = None
    children: Tuple["Feature", ...] = ()
    pointer_fid: Optional[int] = None
    pointer_url: Optional[str] = None


@dataclass(frozen=True)
class Disc:
    """One disc of a release, with everything the catalog lists on it."""

    number: int
    format: str
    is_film: bool = False
    title: str = ""
    features: Tuple[Feature, ...] = ()
    # The commentaries this disc's Extras listing states — plus a single-disc release's
    # "Commentaries:" section entries — in DiscPilot's commentary phrasing; section entries
    # of a release with several or no discs state no disc and stay on the release.
    commentaries: Tuple[Feature, ...] = ()
    pointer_fid: Optional[int] = None
    pointer_url: Optional[str] = None


@dataclass(frozen=True)
class Release:
    """One regional release (e.g. "Blu-ray ALL America - ...") of a film.

    `commentaries` carries the release's stated commentary entries — a release with several or no
    discs' "Commentaries:" section entries, which state no disc; a single-disc release's section entries
    and any Extras-stated ones ride the discs (Disc.commentaries) — tracks of the main feature,
    audio or a text commentary riding a subtitle, never disc titles, each stated in DiscPilot's
    commentary phrasing — and `sections` the page's other labeled sections ("Soundtrack(s)",
    "Notes", …) as ordered (label, text) pairs.
    """

    name: str
    year: Optional[int] = None
    discs: Tuple[Disc, ...] = ()
    commentaries: Tuple[Feature, ...] = ()
    sections: Tuple[Tuple[str, str], ...] = ()


@dataclass(frozen=True)
class FilmComparison:
    """One film's comparison page: its releases and everything they contain."""

    title: str
    year: Optional[int] = None
    format: Optional[str] = None
    director: Optional[str] = None
    imdb_url: Optional[str] = None
    imdb_id: Optional[str] = None
    film_id: Optional[int] = None
    releases: Tuple[Release, ...] = ()


class CatalogSource(Protocol):
    """What the matching layer codes against: search for a film, fetch its comparison.

    Implementations are synchronous (DiscPilot's worker is a synchronous QThread) and raise
    CatalogMiss/CatalogUnavailable rather than returning error values.
    """

    def search(self, query: str) -> Tuple[SearchResult, ...]:
        """Candidate film pages for a title; empty when the catalog has nothing."""

    def get_film(self, film_id: int) -> FilmComparison:
        """One film's full comparison, releases and discs included."""