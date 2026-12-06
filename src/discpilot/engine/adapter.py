"""Translate the public guiserver API into app-owned values."""

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Protocol


@dataclass(frozen=True)
class ScannedTitle:
    number: int
    name: str
    duration: str
    size: str
    chapters: str
    source: str
    output_name: str
    selected: bool


@dataclass(frozen=True)
class EngineProgress:
    current: int
    total: int
    maximum: int
    current_name: str
    total_name: str


class _EngineTitle(Protocol):
    number: int
    name: str
    duration: str
    size: str
    chapters: str
    source_file: str
    output_name: str
    selected: bool


class _EngineSession(Protocol):
    def open(self, source: str) -> Dict[int, _EngineTitle]: ...

    def rip(self, title_numbers: List[int], output_folder: str) -> List[str]: ...

    def cancel(self) -> None: ...

    def close(self) -> None: ...


class _EngineMessage(Protocol):
    code: int
    text: str


class _EngineProgress(Protocol):
    current: int
    total: int
    maximum: int
    current_name: str
    total_name: str


SessionFactory = Callable[..., _EngineSession]


class EngineAdapter:
    """Owns the engine session and keeps its item handles out of the UI."""

    def __init__(
        self,
        on_message: Callable[[str], None],
        on_progress: Callable[[EngineProgress], None],
        session_factory: Optional[SessionFactory] = None,
    ) -> None:
        if session_factory is None:
            from makemkvcon_guiserver import Session

            session_factory = Session
        self._session_factory: SessionFactory = session_factory
        self._on_message = on_message
        self._on_progress = on_progress
        self._session: Optional[_EngineSession] = None

    def scan(self, source: str) -> List[ScannedTitle]:
        self.close()
        self._session = self._session_factory(
            on_message=self._engine_message,
            on_progress=self._engine_progress,
        )
        try:
            titles = self._session.open(source)
            return [
                ScannedTitle(
                    number=title.number,
                    name=title.name,
                    duration=title.duration,
                    size=title.size,
                    chapters=title.chapters,
                    source=title.source_file,
                    output_name=title.output_name,
                    selected=title.selected,
                )
                for title in titles.values()
            ]
        except Exception:
            self.close()
            raise

    def rip(self, title_numbers: List[int], output_folder: str) -> List[str]:
        if self._session is None:
            raise RuntimeError("scan a source before starting a rip")
        return self._session.rip(title_numbers, output_folder)

    def cancel(self) -> None:
        if self._session is not None:
            self._session.cancel()

    def close(self) -> None:
        session, self._session = self._session, None
        if session is not None:
            session.close()

    def _engine_message(self, message: _EngineMessage) -> None:
        if message.text.strip():
            self._on_message(message.text)

    def _engine_progress(self, progress: _EngineProgress) -> None:
        self._on_progress(
            EngineProgress(
                current=progress.current,
                total=progress.total,
                maximum=progress.maximum,
                current_name=progress.current_name,
                total_name=progress.total_name,
            )
        )
