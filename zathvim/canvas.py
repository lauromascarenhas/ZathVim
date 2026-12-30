"""Viewport PDF de alta performance estilo Zathura com overlays Vim.

Recursos:
- Layout contínuo single-page e dual-page (com first-page-column 1 ou 2)
- Rotação 0/90/180/270° com transformação exata de coordenadas PDF ↔ tela
- Cache LRU HiDPI de páginas renderizadas
- Recolor / dark mode instantâneo (QImage Indexed8 LUT em C++)
- Overlays: highlights, comentários por seleção, badge de comentários por página,
  seleção Visual + caret Vim, resultados de busca e hints de links (f/F)
- Seleção por arraste do mouse integrada ao modo Visual
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QModelIndex, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtPdf import QPdfDocument, QPdfDocumentRenderOptions, QPdfLinkModel
from PySide6.QtWidgets import QAbstractScrollArea

from .config import Settings, resolve_color
from .models import DocumentState, Highlight, PageComment
from .text_engine import PageTextIndex


@dataclass
class PageLayout:
    page: int
    rect: QRectF  # posição em coordenadas virtuais do documento (com zoom e rotação)
    pt_w: float   # largura original em pontos PDF (sem rotação)
    pt_h: float   # altura original em pontos PDF (sem rotação)
    scale: float  # pixels virtuais por ponto PDF


@dataclass
class LinkHint:
    label: str
    page: int
    screen_rect: QRectF
    target_page: int  # -1 se URL externa
    target_location: QPointF
    url: str


def _rotation_enum(deg: int) -> QPdfDocumentRenderOptions.Rotation:
    d = deg % 360
    if d == 90:
        return QPdfDocumentRenderOptions.Rotation.Clockwise90
    if d == 180:
        return QPdfDocumentRenderOptions.Rotation.Clockwise180
    if d == 270:
        return QPdfDocumentRenderOptions.Rotation.Clockwise270
    return QPdfDocumentRenderOptions.Rotation.None_


def _apply_recolor(img: QImage, dark_hex: str, light_hex: str) -> QImage:
    """Recolor ultrarrápido usando tabela de cores de 256 níveis (luminância -> paleta)."""
    dark = QColor(dark_hex)
    light = QColor(light_hex)
    gray = img.convertToFormat(QImage.Format.Format_Grayscale8)
    indexed = gray.convertToFormat(QImage.Format.Format_Indexed8)
    # 0 = preto (vira recolor_darkcolor / texto), 255 = branco (vira recolor_lightcolor / fundo)
    lut: list[int] = []
    dr, dg, db = dark.red(), dark.green(), dark.blue()
    lr, lg, lb = light.red(), light.green(), light.blue()
    for i in range(256):
        t = i / 255.0
        r = int(dr + (lr - dr) * t)
        g = int(dg + (lg - dg) * t)
        b = int(db + (lb - db) * t)
        lut.append(QColor(r, g, b).rgb())
    indexed.setColorTable(lut)
    return indexed.convertToFormat(QImage.Format.Format_RGB32)


def _hint_labels(count: int) -> list[str]:
    """Gera rótulos curtos e fáceis de digitar no teclado (home row primeiro)."""
    alphabet = "asdfghjklqwertyuiopzxcvbnm"
    base = len(alphabet)
    if count <= 0:
        return []
    if count <= base:
        return [alphabet[i] for i in range(count)]
    length = 2
    while base**length < count:
        length += 1
    labels: list[str] = []
    for i in range(count):
        n = i
        chars = []
        for _ in range(length):
            chars.append(alphabet[n % base])
            n //= base
        labels.append("".join(reversed(chars)))
    return labels


class PdfCanvas(QAbstractScrollArea):
    """Área de renderização e interação do PDF."""

    pageChanged = Signal(int)
    zoomChanged = Signal(float)
    statusInfoChanged = Signal()
    linkActivated = Signal(int, QPointF, str)  # target_page, location, url
    annotationClicked = Signal(str, str)       # kind ("highlight"|"page_comment"), id
    mouseSelectionFinished = Signal(int, int, int)  # page, anchor, cursor
    caretClicked = Signal(int, int)                 # page, char_index

    def __init__(self, settings: Settings, parent=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.doc: QPdfDocument | None = None
        self.state: DocumentState | None = None
        self.link_model = QPdfLinkModel(self)

        self.zoom: float = 1.0
        self.rotation: int = 0
        self.adjust_mode: str = settings.default_adjust  # "width", "best-fit", "manual"
        self.current_page: int = 0

        self._layouts: list[PageLayout] = []
        self._page_to_layout: dict[int, PageLayout] = {}
        self._total_width: float = 0.0
        self._total_height: float = 0.0

        # Cache LRU de páginas renderizadas e índices de texto
        self._pixmap_cache: OrderedDict[tuple, QPixmap] = OrderedDict()
        self._max_cache_items: int = 24
        self._text_cache: dict[int, PageTextIndex] = {}
        self._links_cache: dict[int, list[tuple[QRectF, int, QPointF, str]]] = {}

        # Overlays ativos
        self.visual_active: bool = False
        self.caret_only: bool = False
        self.visual_line_mode: bool = False
        self.visual_page: int = 0
        self.visual_anchor: int = 0
        self.visual_cursor: int = 0
        self.visual_rects: list[list[float]] = []
        self.visual_caret_rect: list[float] | None = None
        self.caret_line_rect: list[float] | None = None
        self.visual_color_override: str | None = None

        self.search_results: list[tuple[int, list[QRectF]]] = []  # (page, rects_pdf)
        self.search_active_index: int = -1

        self.focused_annot_id: str | None = None

        self.hints_active: bool = False
        self.hints_prefix: str = ""
        self.hints: list[LinkHint] = []

        # Estado de seleção por mouse
        self._mouse_dragging: bool = False
        self._mouse_sel_page: int = -1
        self._mouse_sel_anchor: int = -1
        self._mouse_sel_cursor: int = -1

        # Configurações do widget
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # foco de teclado fica na MainWindow!
        self.viewport().setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.viewport().setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"background-color: {self.settings.default_bg}; border: none;")

        self.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.horizontalScrollBar().valueChanged.connect(self._on_scroll)

    # ── Ciclo de vida do documento ──────────────────────────────────

    def set_document(self, doc: QPdfDocument | None, state: DocumentState | None) -> None:
        self.doc = doc
        self.state = state
        self.link_model.setDocument(doc)
        self.clear_caches()
        self.visual_active = False
        self.hints_active = False
        self.search_results = []
        self.search_active_index = -1
        self.focused_annot_id = None
        self.current_page = 0
        if state is not None:
            self.rotation = state.rotation % 360
            self.zoom = max(self.settings.zoom_min, min(self.settings.zoom_max, state.zoom or 1.0))
        else:
            self.rotation = 0
            self.zoom = 1.0
        self.rebuild_layout()
        self.viewport().update()

    def clear_caches(self) -> None:
        self._pixmap_cache.clear()
        self._text_cache.clear()
        self._links_cache.clear()

    def clear_render_cache(self) -> None:
        self._pixmap_cache.clear()

    def page_text_index(self, page: int) -> PageTextIndex | None:
        if self.doc is None or page < 0 or page >= self.doc.pageCount():
            return None
        if page not in self._text_cache:
            self._text_cache[page] = PageTextIndex(self.doc, page)
        return self._text_cache[page]

    # ── Layout & Zoom ───────────────────────────────────────────────

    def _effective_page_size(self, page: int) -> tuple[float, float, float, float]:
        assert self.doc is not None
        sz = self.doc.pagePointSize(page)
        pt_w, pt_h = max(1.0, float(sz.width())), max(1.0, float(sz.height()))
        if self.rotation % 180 == 90:
            return pt_w, pt_h, pt_h, pt_w
        return pt_w, pt_h, pt_w, pt_h

    def compute_fit_zoom(self, mode: str, page: int | None = None) -> float:
        if self.doc is None or self.doc.pageCount() == 0:
            return 1.0
        p = self.current_page if page is None else max(0, min(self.doc.pageCount() - 1, page))
        _, _, ew, eh = self._effective_page_size(p)
        pad = self.settings.page_padding
        vw = max(100, self.viewport().width() - pad * 2)
        vh = max(100, self.viewport().height() - pad * 2)

        if self.settings.dual_page and self.doc.pageCount() > 1:
            row_w = ew * 2 + pad
        else:
            row_w = ew

        if mode == "width":
            z = vw / max(1.0, row_w)
        else:  # best-fit
            z = min(vw / max(1.0, row_w), vh / max(1.0, eh))
        return max(self.settings.zoom_min, min(self.settings.zoom_max, z))

    def set_adjust_mode(self, mode: str) -> None:
        self.adjust_mode = mode
        if mode in ("width", "best-fit"):
            self.set_zoom(self.compute_fit_zoom(mode), keep_center=True, from_adjust=True)

    def set_zoom(self, zoom: float, keep_center: bool = True, from_adjust: bool = False) -> None:
        clamped = max(self.settings.zoom_min, min(self.settings.zoom_max, zoom))
        if not from_adjust:
            self.adjust_mode = "manual"
        old_page = self.current_page
        old_rel_y = self.current_rel_y()
        self.zoom = clamped
        if self.state is not None:
            self.state.zoom = clamped
        self.rebuild_layout()
        if keep_center and self._layouts:
            self.jump_to_page(old_page, old_rel_y)
        self.zoomChanged.emit(self.zoom)
        self.viewport().update()

    def set_rotation(self, deg: int) -> None:
        self.rotation = deg % 360
        if self.state is not None:
            self.state.rotation = self.rotation
        self.clear_render_cache()
        old_page = self.current_page
        old_rel_y = self.current_rel_y()
        if self.adjust_mode in ("width", "best-fit"):
            self.zoom = self.compute_fit_zoom(self.adjust_mode, old_page)
        self.rebuild_layout()
        self.jump_to_page(old_page, old_rel_y)
        self.viewport().update()

    def rebuild_layout(self) -> None:
        self._layouts.clear()
        self._page_to_layout.clear()
        if self.doc is None or self.doc.pageCount() == 0:
            self._total_width = 0.0
            self._total_height = 0.0
            self._update_scrollbars()
            return

        n = self.doc.pageCount()
        pad = float(self.settings.page_padding)
        rows: list[list[int]] = []

        if self.settings.dual_page and n > 1:
            idx = 0
            if self.settings.first_page_column == 2:
                rows.append([0])
                idx = 1
            while idx < n:
                if idx + 1 < n:
                    rows.append([idx, idx + 1])
                    idx += 2
                else:
                    rows.append([idx])
                    idx += 1
        else:
            rows = [[i] for i in range(n)]

        # Calcula largura máxima de linha para centralizar horizontalmente
        row_dims: list[tuple[list[int], list[tuple[float, float, float, float]], float, float]] = []
        max_row_w = 0.0
        for row in rows:
            sizes = [self._effective_page_size(p) for p in row]
            rw = sum(s[2] * self.zoom for s in sizes) + pad * (len(row) - 1)
            rh = max(s[3] * self.zoom for s in sizes)
            row_dims.append((row, sizes, rw, rh))
            max_row_w = max(max_row_w, rw)

        vw = max(1.0, float(self.viewport().width()))
        canvas_w = max(max_row_w + pad * 2, vw)
        y = pad

        for row, sizes, rw, rh in row_dims:
            x = (canvas_w - rw) * 0.5
            for p, (pt_w, pt_h, ew, eh) in zip(row, sizes):
                w = ew * self.zoom
                h = eh * self.zoom
                rect = QRectF(x, y + (rh - h) * 0.5, w, h)
                layout = PageLayout(page=p, rect=rect, pt_w=pt_w, pt_h=pt_h, scale=self.zoom)
                self._layouts.append(layout)
                self._page_to_layout[p] = layout
                x += w + pad
            y += rh + pad

        self._total_width = canvas_w
        self._total_height = y
        self._update_scrollbars()

    def _update_scrollbars(self) -> None:
        vw = max(1, self.viewport().width())
        vh = max(1, self.viewport().height())
        hbar = self.horizontalScrollBar()
        vbar = self.verticalScrollBar()

        hbar.setPageStep(vw)
        hbar.setRange(0, max(0, int(round(self._total_width - vw))))
        vbar.setPageStep(vh)
        vbar.setRange(0, max(0, int(round(self._total_height - vh))))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.doc is None or self.doc.pageCount() == 0:
            return
        if self.adjust_mode in ("width", "best-fit"):
            new_z = self.compute_fit_zoom(self.adjust_mode, self.current_page)
            if abs(new_z - self.zoom) > 0.002:
                rel_y = self.current_rel_y()
                page = self.current_page
                self.zoom = new_z
                self.rebuild_layout()
                self.jump_to_page(page, rel_y)
                self.zoomChanged.emit(self.zoom)
                return
        self.rebuild_layout()
        self.viewport().update()

    # ── Navegação e Posição ─────────────────────────────────────────

    def _on_scroll(self) -> None:
        if self.hints_active:
            self._rebuild_visible_hints()
        new_page = self._detect_current_page()
        if new_page != self.current_page:
            self.current_page = new_page
            if self.state is not None:
                self.state.last_page = new_page
            self.pageChanged.emit(new_page)
        if self.state is not None:
            self.state.last_rel_y = self.current_rel_y()
        self.viewport().update()

    def _detect_current_page(self) -> int:
        if not self._layouts:
            return 0
        vy = self.verticalScrollBar().value()
        vh = self.viewport().height()
        probe_y = vy + min(vh * 0.35, 220.0)
        best = self._layouts[0]
        best_dist = float("inf")
        for lay in self._layouts:
            if lay.rect.top() <= probe_y <= lay.rect.bottom():
                return lay.page
            dist = min(abs(probe_y - lay.rect.top()), abs(probe_y - lay.rect.bottom()))
            if dist < best_dist:
                best_dist = dist
                best = lay
        return best.page

    def current_rel_y(self) -> float:
        lay = self._page_to_layout.get(self.current_page)
        if lay is None or lay.rect.height() <= 0:
            return 0.0
        vy = self.verticalScrollBar().value()
        return max(0.0, min(1.0, (vy - lay.rect.top()) / lay.rect.height()))

    def current_rel_x(self) -> float:
        lay = self._page_to_layout.get(self.current_page)
        if lay is None or lay.rect.width() <= 0:
            return 0.0
        vx = self.horizontalScrollBar().value()
        return max(0.0, min(1.0, (vx - lay.rect.left()) / lay.rect.width()))

    def jump_to_page(self, page: int, rel_y: float = 0.0, rel_x: float | None = None) -> None:
        if not self._layouts:
            return
        p = max(0, min(len(self._layouts) - 1, page))
        lay = self._page_to_layout.get(p)
        if lay is None:
            return
        target_y = lay.rect.top() - self.settings.page_padding * 0.6 + rel_y * lay.rect.height()
        self.verticalScrollBar().setValue(int(round(target_y)))
        if rel_x is not None:
            target_x = lay.rect.left() + rel_x * lay.rect.width()
            self.horizontalScrollBar().setValue(int(round(target_x)))
        if p != self.current_page:
            self.current_page = p
            self.pageChanged.emit(p)
        if self.state is not None:
            self.state.last_page = p
            self.state.last_rel_y = max(0.0, min(1.0, rel_y))
        self.viewport().update()

    def ensure_pdf_rect_visible(self, page: int, rect_pdf: list[float] | QRectF) -> None:
        lay = self._page_to_layout.get(page)
        if lay is None:
            return
        if isinstance(rect_pdf, QRectF):
            r = rect_pdf
        else:
            r = QRectF(rect_pdf[0], rect_pdf[1], rect_pdf[2], rect_pdf[3])
        vr = self.pdf_rect_to_virtual(lay, r)
        vbar = self.verticalScrollBar()
        hbar = self.horizontalScrollBar()
        vy, vh = vbar.value(), self.viewport().height()
        vx, vw = hbar.value(), self.viewport().width()
        margin_y = 60.0
        margin_x = 40.0
        if vr.top() < vy + margin_y:
            vbar.setValue(int(round(vr.top() - margin_y)))
        elif vr.bottom() > vy + vh - margin_y:
            vbar.setValue(int(round(vr.bottom() - vh + margin_y)))
        if vr.left() < vx + margin_x:
            hbar.setValue(int(round(vr.left() - margin_x)))
        elif vr.right() > vx + vw - margin_x:
            hbar.setValue(int(round(vr.right() - vw + margin_x)))

    def scroll_by(self, dx: float, dy: float) -> None:
        self.horizontalScrollBar().setValue(int(round(self.horizontalScrollBar().value() + dx)))
        self.verticalScrollBar().setValue(int(round(self.verticalScrollBar().value() + dy)))

    def page_top_pdf_y(self, page: int) -> float:
        lay = self._page_to_layout.get(page)
        if lay is None:
            return 0.0
        vy = self.verticalScrollBar().value()
        dy = max(0.0, vy - lay.rect.top())
        return dy / max(0.001, lay.scale)

    def scroll_to_page_bottom(self, page: int) -> None:
        lay = self._page_to_layout.get(page)
        if lay is None:
            return
        vh = self.viewport().height()
        target_y = lay.rect.bottom() - vh + self.settings.page_padding * 0.6
        self.verticalScrollBar().setValue(int(round(max(lay.rect.top() - 8, target_y))))

    # ── Transformação exata de coordenadas PDF ↔ Viewport ───────────

    def pdf_rect_to_virtual(self, lay: PageLayout, r: QRectF) -> QRectF:
        """Mapeia retângulo em pontos PDF (origem topo-esq) para coordenadas virtuais (com rotação)."""
        rot = self.rotation % 360
        pw, ph = lay.pt_w, lay.pt_h
        s = lay.scale
        x0, y0, x1, y1 = r.left(), r.top(), r.right(), r.bottom()

        if rot == 0:
            vx0, vy0, vx1, vy1 = x0, y0, x1, y1
        elif rot == 90:
            vx0, vy0, vx1, vy1 = ph - y1, x0, ph - y0, x1
        elif rot == 180:
            vx0, vy0, vx1, vy1 = pw - x1, ph - y1, pw - x0, ph - y0
        else:  # 270
            vx0, vy0, vx1, vy1 = y0, pw - x1, y1, pw - x0

        return QRectF(
            lay.rect.left() + vx0 * s,
            lay.rect.top() + vy0 * s,
            max(1.0, (vx1 - vx0) * s),
            max(1.0, (vy1 - vy0) * s),
        )

    def pdf_rect_to_screen(self, lay: PageLayout, r: QRectF) -> QRectF:
        vr = self.pdf_rect_to_virtual(lay, r)
        ox = self.horizontalScrollBar().value()
        oy = self.verticalScrollBar().value()
        return vr.translated(-ox, -oy)

    def screen_to_pdf_point(self, sx: float, sy: float) -> tuple[int, float, float] | None:
        vx = sx + self.horizontalScrollBar().value()
        vy = sy + self.verticalScrollBar().value()
        for lay in self._layouts:
            if lay.rect.contains(vx, vy):
                lx = (vx - lay.rect.left()) / max(0.001, lay.scale)
                ly = (vy - lay.rect.top()) / max(0.001, lay.scale)
                rot = self.rotation % 360
                pw, ph = lay.pt_w, lay.pt_h
                if rot == 0:
                    px, py = lx, ly
                elif rot == 90:
                    px, py = ly, ph - lx
                elif rot == 180:
                    px, py = pw - lx, ph - ly
                else:  # 270
                    px, py = pw - ly, lx
                return lay.page, px, py
        return None

    # ── Hints de Links (f / F) ──────────────────────────────────────

    def _page_links(self, page: int) -> list[tuple[QRectF, int, QPointF, str]]:
        if self.doc is None:
            return []
        if page in self._links_cache:
            return self._links_cache[page]
        self.link_model.setPage(page)
        out: list[tuple[QRectF, int, QPointF, str]] = []
        rows = self.link_model.rowCount(QModelIndex())
        role_rect = int(QPdfLinkModel.Role.Rectangle.value)
        role_page = int(QPdfLinkModel.Role.Page.value)
        role_loc = int(QPdfLinkModel.Role.Location.value)
        role_url = int(QPdfLinkModel.Role.Url.value)
        for row in range(rows):
            idx = self.link_model.index(row, 0)
            rect = self.link_model.data(idx, role_rect)
            tpage = self.link_model.data(idx, role_page)
            tloc = self.link_model.data(idx, role_loc)
            turl = self.link_model.data(idx, role_url)
            if isinstance(rect, QRectF):
                url_str = turl.toString() if hasattr(turl, "toString") else str(turl or "")
                loc_pt = tloc if isinstance(tloc, QPointF) else QPointF(0, 0)
                page_int = int(tpage) if isinstance(tpage, int) and tpage >= 0 else -1
                if page_int >= 0 or url_str:
                    out.append((rect, page_int, loc_pt, url_str))
        self._links_cache[page] = out
        return out

    def start_hints(self) -> int:
        self.hints_active = True
        self.hints_prefix = ""
        self._rebuild_visible_hints()
        self.viewport().update()
        return len(self.hints)

    def stop_hints(self) -> None:
        self.hints_active = False
        self.hints_prefix = ""
        self.hints.clear()
        self.viewport().update()

    def _rebuild_visible_hints(self) -> None:
        self.hints.clear()
        if self.doc is None:
            return
        vp_rect = QRectF(0, 0, self.viewport().width(), self.viewport().height())
        candidates: list[tuple[int, QRectF, int, QPointF, str]] = []
        for lay in self._visible_layouts():
            for rect_pdf, tpage, tloc, turl in self._page_links(lay.page):
                sr = self.pdf_rect_to_screen(lay, rect_pdf)
                if sr.intersects(vp_rect):
                    candidates.append((lay.page, sr, tpage, tloc, turl))
        labels = _hint_labels(len(candidates))
        for label, (page, sr, tpage, tloc, turl) in zip(labels, candidates):
            self.hints.append(LinkHint(label, page, sr, tpage, tloc, turl))

    # ── Renderização & Cache LRU ────────────────────────────────────

    def _visible_layouts(self) -> list[PageLayout]:
        ox = self.horizontalScrollBar().value()
        oy = self.verticalScrollBar().value()
        vp = QRectF(ox, oy, self.viewport().width(), self.viewport().height()).adjusted(0, -120, 0, 120)
        return [lay for lay in self._layouts if lay.rect.intersects(vp)]

    def _get_page_pixmap(self, lay: PageLayout) -> QPixmap:
        assert self.doc is not None
        dpr = min(self.settings.render_scale_cap, max(1.0, float(self.devicePixelRatioF())))
        px_w = max(1, int(round(lay.rect.width() * dpr)))
        px_h = max(1, int(round(lay.rect.height() * dpr)))
        recolor_key = (
            (self.settings.recolor_darkcolor, self.settings.recolor_lightcolor)
            if self.settings.recolor
            else None
        )
        key = (lay.page, px_w, px_h, self.rotation, recolor_key)

        if key in self._pixmap_cache:
            self._pixmap_cache.move_to_end(key)
            return self._pixmap_cache[key]

        opts = QPdfDocumentRenderOptions()
        opts.setRotation(_rotation_enum(self.rotation))
        opts.setRenderFlags(QPdfDocumentRenderOptions.RenderFlag.OptimizedForLcd)
        raw = self.doc.render(lay.page, QSize(px_w, px_h), opts)

        # QPdfDocument.render() retorna fundo transparente (ARGB32 alpha=0).
        # Compõe sempre sobre papel branco opaco antes de exibir ou aplicar recolor!
        img = QImage(raw.size(), QImage.Format.Format_RGB32)
        img.fill(Qt.GlobalColor.white)
        if not raw.isNull():
            comp = QPainter(img)
            comp.drawImage(0, 0, raw)
            comp.end()

        if self.settings.recolor and not img.isNull():
            img = _apply_recolor(
                img,
                self.settings.recolor_darkcolor,
                self.settings.recolor_lightcolor,
            )

        pm = QPixmap.fromImage(img)
        pm.setDevicePixelRatio(dpr)
        self._pixmap_cache[key] = pm
        while len(self._pixmap_cache) > self._max_cache_items:
            self._pixmap_cache.popitem(last=False)
        return pm

    def _page_comment_badge_rect(self, lay: PageLayout) -> QRectF:
        sr = QRectF(
            lay.rect.left() - self.horizontalScrollBar().value(),
            lay.rect.top() - self.verticalScrollBar().value(),
            lay.rect.width(),
            lay.rect.height(),
        )
        return QRectF(sr.right() - 48, sr.top() + 8, 40, 22)

    def paintEvent(self, event) -> None:
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        bg = QColor(self.settings.default_bg)
        painter.fillRect(self.viewport().rect(), bg)

        if self.doc is None or self.doc.pageCount() == 0:
            self._paint_empty_state(painter)
            return

        ox = self.horizontalScrollBar().value()
        oy = self.verticalScrollBar().value()

        # Indexa resultados de busca por página para desenho rápido
        search_by_page: dict[int, list[tuple[int, list[QRectF]]]] = {}
        for idx, (sp, srects) in enumerate(self.search_results):
            search_by_page.setdefault(sp, []).append((idx, srects))

        for lay in self._visible_layouts():
            screen_page_rect = lay.rect.translated(-ox, -oy)

            # Sombra / borda sutil da página
            painter.fillRect(
                screen_page_rect.translated(2, 3), QColor(0, 0, 0, 85)
            )

            # Página renderizada
            pm = self._get_page_pixmap(lay)
            painter.drawPixmap(screen_page_rect.topLeft(), pm)

            # Borda fina
            painter.setPen(QPen(QColor("#2E3440"), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(screen_page_rect)

            # 1) Resultados de busca
            if lay.page in search_by_page:
                for idx, srects in search_by_page[lay.page]:
                    is_active = idx == self.search_active_index
                    fill = QColor("#EBCB8B" if is_active else "#88C0D0")
                    fill.setAlpha(140 if is_active else 85)
                    pen = QPen(QColor("#D08770" if is_active else "#5E81AC"), 1.6 if is_active else 0.8)
                    for r in srects:
                        sr = self.pdf_rect_to_screen(lay, r)
                        painter.fillRect(sr, fill)
                        painter.setPen(pen)
                        painter.drawRect(sr)

            # 2) Highlights e comentários por seleção
            if self.state is not None and self.settings.show_annotations:
                for hl in self.state.highlights_on_page(lay.page):
                    self._paint_highlight(painter, lay, hl)

            # 3) Seleção Visual + caret Vim
            if self.visual_active and lay.page == self.visual_page:
                self._paint_visual_selection(painter, lay)

            # 4) Badge de comentário(s) da página
            if self.state is not None and self.settings.show_annotations and self.settings.show_page_comment_badge:
                pcs = self.state.page_comments_on_page(lay.page)
                if pcs:
                    self._paint_page_comment_badge(painter, lay, pcs)

            # 5) Número discreto da página (canto inferior direito quando há espaço)
            if self.settings.show_page_numbers and screen_page_rect.width() > 120:
                font = QFont(self.font())
                font.setPointSize(8)
                painter.setFont(font)
                painter.setPen(QColor(136, 192, 208, 120))
                painter.drawText(
                    screen_page_rect.adjusted(0, 0, -6, -4),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
                    f"{lay.page + 1}",
                )

        # 6) Hints de links (f / F) por cima de tudo
        if self.hints_active:
            self._paint_hints(painter)

    def _paint_empty_state(self, painter: QPainter) -> None:
        rect = self.viewport().rect()
        title_font = QFont(self.font())
        title_font.setPointSize(20)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor("#88C0D0"))
        painter.drawText(rect.adjusted(0, -56, 0, 0), Qt.AlignmentFlag.AlignCenter, "ZathVim")

        sub_font = QFont(self.font())
        sub_font.setPointSize(11)
        painter.setFont(sub_font)
        painter.setPen(QColor("#7B8599"))
        painter.drawText(
            rect.adjusted(0, 16, 0, 0),
            Qt.AlignmentFlag.AlignCenter,
            "Use  :open arquivo.pdf  para abrir um PDF\nPressione  F1  ou  g?  para ver todos os atalhos",
        )

    def _paint_highlight(self, painter: QPainter, lay: PageLayout, hl: Highlight) -> None:
        base = QColor(resolve_color(hl.color))
        is_focused = hl.id == self.focused_annot_id
        alpha = int(255 * min(0.75, self.settings.highlight_opacity + (0.14 if is_focused else 0.0)))
        fill = QColor(base.red(), base.green(), base.blue(), alpha)

        painter.save()
        if self.settings.recolor:
            # Em dark mode usa Screen para manter texto legível e cor vibrante
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Screen)
            fill.setAlpha(int(255 * (0.48 if is_focused else 0.34)))
        else:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)

        for r in hl.rects:
            sr = self.pdf_rect_to_screen(lay, QRectF(r[0], r[1], r[2], r[3])).adjusted(-1, -1, 1, 1)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(sr, 2.0, 2.0)

        painter.restore()

        # Destaque extra quando focado ou quando possui comentário por seleção
        if is_focused:
            border_pen = QPen(base.lighter(120), 2.0)
            painter.setPen(border_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for r in hl.rects:
                sr = self.pdf_rect_to_screen(lay, QRectF(r[0], r[1], r[2], r[3])).adjusted(-2, -2, 2, 2)
                painter.drawRoundedRect(sr, 2.0, 2.0)

        if hl.is_commented and hl.rects:
            first = hl.rects[0]
            sr0 = self.pdf_rect_to_screen(lay, QRectF(first[0], first[1], first[2], first[3]))
            # Pequena tag lateral + ícone de comentário
            marker_rect = QRectF(sr0.left() - 16, sr0.top(), 14, 14)
            page_sr = lay.rect.translated(-self.horizontalScrollBar().value(), -self.verticalScrollBar().value())
            if marker_rect.left() < page_sr.left() + 2:
                marker_rect.moveLeft(page_sr.left() + 2)
            painter.setPen(QPen(QColor("#14171D"), 1.0))
            painter.setBrush(base)
            painter.drawRoundedRect(marker_rect, 3.0, 3.0)
            f = QFont(self.font())
            f.setPointSize(7)
            f.setBold(True)
            painter.setFont(f)
            painter.setPen(QColor("#14171D"))
            painter.drawText(marker_rect, Qt.AlignmentFlag.AlignCenter, "C")

    def _paint_visual_selection(self, painter: QPainter, lay: PageLayout) -> None:
        base = QColor(resolve_color(self.visual_color_override or self.settings.highlight_color))

        if self.caret_only:
            # Em modo CARET: guia sutil de linha (se V) + cursor nítido sem seleção ancorada
            if self.visual_line_mode and self.caret_line_rect:
                lr = self.caret_line_rect
                sr = self.pdf_rect_to_screen(lay, QRectF(lr[0], lr[1], lr[2], lr[3])).adjusted(-2, -1, 2, 1)
                guide = QColor("#81A1C1")
                guide.setAlpha(45)
                painter.fillRect(sr, guide)
                painter.setPen(QPen(QColor("#81A1C1"), 1.0, Qt.PenStyle.DashLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(sr)

            if self.visual_caret_rect:
                cr = self.visual_caret_rect
                sr = self.pdf_rect_to_screen(lay, QRectF(cr[0], cr[1], cr[2], cr[3]))
                char_fill = QColor(base.red(), base.green(), base.blue(), 85)
                painter.fillRect(sr.adjusted(-1, -1, 1, 1), char_fill)
                caret_col = QColor("#5E81AC" if not self.settings.recolor else "#88C0D0")
                caret = QRectF(sr.left() - 1.5, sr.top() - 2.0, 3.0, max(12.0, sr.height() + 4.0))
                painter.fillRect(caret, caret_col)
                painter.setPen(QPen(caret_col, 1.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(sr.adjusted(-1.0, -1.0, 1.0, 1.0))
            return

        # Em modo VISUAL: faixa de seleção contínua + caret coral na ponta ativa
        fill = QColor(base.red(), base.green(), base.blue(), 110)
        border = QPen(base.darker(115) if not self.settings.recolor else base.lighter(120), 0.9)
        for r in self.visual_rects:
            sr = self.pdf_rect_to_screen(lay, QRectF(r[0], r[1], r[2], r[3])).adjusted(-1, -1, 1, 1)
            painter.fillRect(sr, fill)
            painter.setPen(border)
            painter.drawRoundedRect(sr, 2.0, 2.0)

        if self.visual_caret_rect:
            cr = self.visual_caret_rect
            sr = self.pdf_rect_to_screen(lay, QRectF(cr[0], cr[1], cr[2], cr[3]))
            caret = QRectF(sr.left() - 1.5, sr.top() - 2.0, 3.0, max(12.0, sr.height() + 4.0))
            painter.fillRect(caret, QColor("#BF616A"))
            painter.setPen(QPen(QColor("#BF616A"), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(sr.adjusted(-0.5, -0.5, 0.5, 0.5))

    def _paint_page_comment_badge(
        self, painter: QPainter, lay: PageLayout, pcs: list[PageComment]
    ) -> None:
        badge = self._page_comment_badge_rect(lay)
        is_focused = any(pc.id == self.focused_annot_id for pc in pcs)
        col = QColor(resolve_color(pcs[0].color))
        painter.setPen(QPen(QColor("#ECEFF4" if is_focused else "#14171D"), 2.0 if is_focused else 1.0))
        painter.setBrush(col)
        painter.drawRoundedRect(badge, 5.0, 5.0)
        f = QFont(self.font())
        f.setPointSize(8)
        f.setBold(True)
        painter.setFont(f)
        painter.setPen(QColor("#14171D"))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, f"P:{len(pcs)}")

    def _paint_hints(self, painter: QPainter) -> None:
        f = QFont(self.font())
        f.setPointSize(9)
        f.setBold(True)
        painter.setFont(f)
        fm = QFontMetrics(f)
        prefix = self.hints_prefix.lower()

        for hint in self.hints:
            if prefix and not hint.label.startswith(prefix):
                continue
            tw = fm.horizontalAdvance(hint.label) + 10
            th = fm.height() + 4
            rect = QRectF(hint.screen_rect.left(), hint.screen_rect.top(), tw, th)
            painter.setPen(QPen(QColor("#14171D"), 1.2))
            painter.setBrush(QColor("#EBCB8B"))
            painter.drawRoundedRect(rect, 3.0, 3.0)

            if prefix:
                matched = hint.label[: len(prefix)]
                rest = hint.label[len(prefix) :]
                x = rect.left() + 5
                y = rect.top() + fm.ascent() + 2
                painter.setPen(QColor("#BF616A"))
                painter.drawText(QPointF(x, y), matched)
                x += fm.horizontalAdvance(matched)
                painter.setPen(QColor("#14171D"))
                painter.drawText(QPointF(x, y), rest)
            else:
                painter.setPen(QColor("#14171D"))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, hint.label)

    # ── Eventos de Mouse (opcionais, integram com Vim Visual) ───────

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self.doc is None or event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()

        # Clique no badge de comentário da página
        if self.state is not None and self.settings.show_annotations:
            for lay in self._visible_layouts():
                pcs = self.state.page_comments_on_page(lay.page)
                if pcs and self._page_comment_badge_rect(lay).contains(pos):
                    self.annotationClicked.emit("page_comment", pcs[0].id)
                    return

        hit = self.screen_to_pdf_point(pos.x(), pos.y())
        if hit is None:
            return
        page, px, py = hit

        # Clique em link interno/externo (se não houver seleção por arraste)
        lay = self._page_to_layout.get(page)
        if lay is not None:
            for rect_pdf, tpage, tloc, turl in self._page_links(page):
                if rect_pdf.contains(px, py):
                    self.linkActivated.emit(tpage, tloc, turl)
                    return

        # Clique em highlight comentado abre/foca o comentário
        if self.state is not None and self.settings.show_annotations:
            for hl in self.state.highlights_on_page(page):
                for r in hl.rects:
                    if QRectF(r[0], r[1], r[2], r[3]).contains(px, py):
                        self.focused_annot_id = hl.id
                        self.viewport().update()
                        if hl.is_commented:
                            self.annotationClicked.emit("highlight", hl.id)
                        break

        # Inicia possível arraste de seleção de texto
        pti = self.page_text_index(page)
        if pti is not None and pti.length > 0:
            idx = pti.hit_test(px, py)
            if idx is not None:
                self._mouse_dragging = True
                self._mouse_sel_page = page
                self._mouse_sel_anchor = idx
                self._mouse_sel_cursor = idx

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._mouse_dragging or self.doc is None:
            return
        pos = event.position()
        hit = self.screen_to_pdf_point(pos.x(), pos.y())
        if hit is None:
            return
        page, px, py = hit
        if page != self._mouse_sel_page:
            return
        pti = self.page_text_index(page)
        if pti is None:
            return
        idx = pti.hit_test(px, py)
        if idx is not None and idx != self._mouse_sel_cursor:
            self._mouse_sel_cursor = idx
            _, _, _, rects = pti.selection_data(self._mouse_sel_anchor, idx, False)
            self.visual_active = True
            self.visual_line_mode = False
            self.visual_page = page
            self.visual_anchor = self._mouse_sel_anchor
            self.visual_cursor = idx
            self.visual_rects = rects
            self.visual_caret_rect = pti.char_rect(idx)
            self.viewport().update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if not self._mouse_dragging:
            return
        self._mouse_dragging = False
        if self._mouse_sel_anchor != self._mouse_sel_cursor:
            self.mouseSelectionFinished.emit(
                self._mouse_sel_page, self._mouse_sel_anchor, self._mouse_sel_cursor
            )
        elif self.visual_active and self.caret_only:
            self.caretClicked.emit(self._mouse_sel_page, self._mouse_sel_cursor)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta > 0:
                self.set_zoom(self.zoom * (1.0 + self.settings.zoom_step))
            elif delta < 0:
                self.set_zoom(self.zoom / (1.0 + self.settings.zoom_step))
            event.accept()
            return
        super().wheelEvent(event)
