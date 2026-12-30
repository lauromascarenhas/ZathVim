"""Modelos de dados para highlights, comentários, marks e histórico undo/redo."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any
import copy
import uuid


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


@dataclass
class Highlight:
    """Highlight de texto — opcionalmente com comentário por seleção."""

    page: int  # 0-indexed
    start_index: int
    end_index: int  # inclusive
    text: str
    rects: list[list[float]]  # [[x, y, w, h], ...] em coordenadas de pontos PDF (não rotacionadas)
    color: str = "yellow"
    comment: str = ""
    id: str = field(default_factory=lambda: _new_id("hl"))
    created_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)

    @property
    def is_commented(self) -> bool:
        return bool(self.comment.strip())

    @property
    def kind(self) -> str:
        return "selection_comment" if self.is_commented else "highlight"

    def bounding_rect(self) -> tuple[float, float, float, float]:
        if not self.rects:
            return (0.0, 0.0, 0.0, 0.0)
        x0 = min(r[0] for r in self.rects)
        y0 = min(r[1] for r in self.rects)
        x1 = max(r[0] + r[2] for r in self.rects)
        y1 = max(r[1] + r[3] for r in self.rects)
        return (x0, y0, x1 - x0, y1 - y0)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Highlight":
        return cls(
            id=str(data.get("id") or _new_id("hl")),
            page=int(data["page"]),
            start_index=int(data.get("start_index", -1)),
            end_index=int(data.get("end_index", -1)),
            text=str(data.get("text", "")),
            rects=[[float(v) for v in r] for r in data.get("rects", [])],
            color=str(data.get("color", "yellow")),
            comment=str(data.get("comment", "")),
            created_at=str(data.get("created_at") or _now_iso()),
            updated_at=str(data.get("updated_at") or _now_iso()),
        )


@dataclass
class PageComment:
    """Comentário associado a uma página inteira."""

    page: int  # 0-indexed
    text: str
    color: str = "blue"
    id: str = field(default_factory=lambda: _new_id("pc"))
    created_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PageComment":
        return cls(
            id=str(data.get("id") or _new_id("pc")),
            page=int(data["page"]),
            text=str(data.get("text", "")),
            color=str(data.get("color", "blue")),
            created_at=str(data.get("created_at") or _now_iso()),
            updated_at=str(data.get("updated_at") or _now_iso()),
        )


@dataclass
class Mark:
    """Marca de posição estilo Vim (m<char> / '<char>)."""

    page: int
    rel_y: float = 0.0  # 0.0..1.0 dentro da página
    rel_x: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Mark":
        return cls(
            page=int(data.get("page", 0)),
            rel_y=float(data.get("rel_y", 0.0)),
            rel_x=float(data.get("rel_x", 0.0)),
        )


@dataclass
class Bookmark:
    """Bookmark nomeado estilo Zathura (:bmark / :blist / :bdelete)."""

    name: str
    page: int
    rel_y: float = 0.0
    created_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Bookmark":
        return cls(
            name=str(data.get("name", "")),
            page=int(data.get("page", 0)),
            rel_y=float(data.get("rel_y", 0.0)),
            created_at=str(data.get("created_at") or _now_iso()),
        )


@dataclass
class DocumentState:
    """Estado persistido de um documento PDF."""

    pdf_path: str = ""
    pdf_sha256: str = ""
    last_page: int = 0
    last_rel_y: float = 0.0
    zoom: float = 1.0
    rotation: int = 0  # 0, 90, 180, 270
    highlights: list[Highlight] = field(default_factory=list)
    page_comments: list[PageComment] = field(default_factory=list)
    marks: dict[str, Mark] = field(default_factory=dict)
    bookmarks: dict[str, Bookmark] = field(default_factory=dict)

    def highlights_on_page(self, page: int) -> list[Highlight]:
        return sorted(
            (h for h in self.highlights if h.page == page),
            key=lambda h: (
                h.bounding_rect()[1],
                h.bounding_rect()[0],
                h.start_index,
            ),
        )

    def page_comments_on_page(self, page: int) -> list[PageComment]:
        return [c for c in self.page_comments if c.page == page]

    def sorted_highlights(self) -> list[Highlight]:
        return sorted(
            self.highlights,
            key=lambda h: (
                h.page,
                h.bounding_rect()[1],
                h.bounding_rect()[0],
                h.start_index,
            ),
        )

    def sorted_page_comments(self) -> list[PageComment]:
        return sorted(self.page_comments, key=lambda c: (c.page, c.created_at))

    def all_annotations_sorted(self) -> list[tuple[str, Highlight | PageComment]]:
        """Retorna lista unificada ordenada por página e posição."""
        items: list[tuple[tuple[int, int, float, float], str, Highlight | PageComment]] = []
        for pc in self.page_comments:
            items.append(((pc.page, 0, -1.0, 0.0), "page_comment", pc))
        for hl in self.highlights:
            bx, by, _, _ = hl.bounding_rect()
            items.append(((hl.page, 1, by, bx), hl.kind, hl))
        items.sort(key=lambda t: t[0])
        return [(kind, obj) for _, kind, obj in items]

    def find_highlight(self, hl_id: str) -> Highlight | None:
        for h in self.highlights:
            if h.id == hl_id:
                return h
        return None

    def find_page_comment(self, pc_id: str) -> PageComment | None:
        for c in self.page_comments:
            if c.id == pc_id:
                return c
        return None

    def snapshot_annotations(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        return (
            [h.to_dict() for h in copy.deepcopy(self.highlights)],
            [c.to_dict() for c in copy.deepcopy(self.page_comments)],
        )

    def restore_annotations(
        self, snap: tuple[list[dict[str, Any]], list[dict[str, Any]]]
    ) -> None:
        hls, pcs = snap
        self.highlights = [Highlight.from_dict(d) for d in hls]
        self.page_comments = [PageComment.from_dict(d) for d in pcs]

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 1,
            "pdf_path": self.pdf_path,
            "pdf_sha256": self.pdf_sha256,
            "last_page": self.last_page,
            "last_rel_y": self.last_rel_y,
            "zoom": self.zoom,
            "rotation": self.rotation,
            "highlights": [h.to_dict() for h in self.highlights],
            "page_comments": [c.to_dict() for c in self.page_comments],
            "marks": {k: v.to_dict() for k, v in self.marks.items()},
            "bookmarks": {k: v.to_dict() for k, v in self.bookmarks.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DocumentState":
        state = cls(
            pdf_path=str(data.get("pdf_path", "")),
            pdf_sha256=str(data.get("pdf_sha256", "")),
            last_page=int(data.get("last_page", 0)),
            last_rel_y=float(data.get("last_rel_y", 0.0)),
            zoom=float(data.get("zoom", 1.0)),
            rotation=int(data.get("rotation", 0)) % 360,
        )
        for hd in data.get("highlights", []):
            try:
                state.highlights.append(Highlight.from_dict(hd))
            except (KeyError, ValueError, TypeError):
                continue
        for cd in data.get("page_comments", []):
            try:
                state.page_comments.append(PageComment.from_dict(cd))
            except (KeyError, ValueError, TypeError):
                continue
        for mk, mv in (data.get("marks") or {}).items():
            try:
                state.marks[str(mk)] = Mark.from_dict(mv)
            except (ValueError, TypeError):
                continue
        for bk, bv in (data.get("bookmarks") or {}).items():
            try:
                state.bookmarks[str(bk)] = Bookmark.from_dict(bv)
            except (ValueError, TypeError):
                continue
        return state


class UndoStack:
    """Pilha de undo/redo para operações de highlights e comentários."""

    def __init__(self, limit: int = 80) -> None:
        self._limit = limit
        self._undo: list[tuple[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]]] = []
        self._redo: list[tuple[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]]] = []

    def clear(self) -> None:
        self._undo.clear()
        self._redo.clear()

    def push(self, label: str, state: DocumentState) -> None:
        self._undo.append((label, state.snapshot_annotations()))
        if len(self._undo) > self._limit:
            self._undo.pop(0)
        self._redo.clear()

    def undo(self, state: DocumentState) -> str | None:
        if not self._undo:
            return None
        label, prev_snap = self._undo.pop()
        self._redo.append((label, state.snapshot_annotations()))
        state.restore_annotations(prev_snap)
        return label

    def redo(self, state: DocumentState) -> str | None:
        if not self._redo:
            return None
        label, next_snap = self._redo.pop()
        self._undo.append((label, state.snapshot_annotations()))
        state.restore_annotations(next_snap)
        return label
