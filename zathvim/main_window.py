"""Janela principal do ZathVim e máquina de estados Vim completa."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import shlex
import webbrowser

from PySide6.QtCore import QModelIndex, QPointF, QRectF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QDesktopServices,
    QGuiApplication,
    QKeyEvent,
    QPainter,
)
from PySide6.QtPdf import (
    QPdfBookmarkModel,
    QPdfDocument,
    QPdfDocumentRenderOptions,
    QPdfSearchModel,
)
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QMainWindow, QSplitter, QVBoxLayout, QWidget

from .canvas import PdfCanvas
from .config import (
    HIGHLIGHT_COLOR_LABELS,
    HIGHLIGHT_COLOR_ORDER,
    HIGHLIGHT_COLORS,
    Settings,
    resolve_color,
)
from .keybinds import HELP_SECTIONS
from .models import Bookmark, DocumentState, Highlight, Mark, PageComment, UndoStack
from .panels import AnnotationsPanel, CommentEditorOverlay, HelpOverlay, TocPanel
from .pdf_export import export_annotated_pdf, import_pdf_annotations
from .statusbar import VimInputBar, ZathStatusBar
from .storage import (
    export_markdown,
    import_state_json,
    load_document_state,
    save_document_state,
)
from .text_engine import _merge_line_rects
from .theme import STYLESHEET


def _rects_overlap(a: list[float], b: list[float]) -> bool:
    ax0, ay0, ax1, ay1 = a[0], a[1], a[0] + a[2], a[1] + a[3]
    bx0, by0, bx1, by1 = b[0], b[1], b[0] + b[2], b[1] + b[3]
    return not (ax1 < bx0 or bx1 < ax0 or ay1 < by0 or by1 < ay0)


class MainWindow(QMainWindow):
    """Orquestrador principal: PDF canvas, painéis, barra Vim e atalhos."""

    def __init__(self, initial_pdf: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("ZathVim")
        self.resize(1220, 860)
        self.setStyleSheet(STYLESHEET)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.settings = Settings.load()
        self.doc = QPdfDocument(self)
        self.bookmark_model = QPdfBookmarkModel(self)
        self.search_model = QPdfSearchModel(self)
        self.search_model.setDocument(self.doc)
        self.bookmark_model.setDocument(self.doc)

        self.state = DocumentState()
        self.undo_stack = UndoStack()
        self.current_file: Path | None = None

        # Máquina de estados Vim
        self.mode: str = "NORMAL"  # NORMAL, VISUAL, V-LINE, V-HL, V-CMT, HINT, MARK, JUMP, INDEX, ANNOTS, COMMENT, HELP, COMMAND, SEARCH
        self._visual_intent: str = "normal"  # "normal" | "highlight" | "comment"
        self._count_buf: str = ""
        self._pending: str = ""  # ex: "g", "c", "z", "[", "]", ",", "Z", "i", "f", "F"
        self._hint_display_only: bool = False
        self._last_visual_selection: tuple[int, int, int] | None = None
        self._last_caret: tuple[int, int] | None = None

        # Jumplist (Ctrl+o / Ctrl+i)
        self._jumplist: list[tuple[int, float]] = []
        self._jump_idx: int = -1

        # Busca
        self._search_direction: int = 1  # +1 forward, -1 backward
        self._search_query: str = ""
        self._search_pending_jump: bool = False
        self._search_origin_page: int = 0
        self.search_model.statusChanged.connect(self._on_search_status)

        # Estado de apresentação / tela cheia
        self._presentation_mode: bool = False
        self._pre_present_state: dict = {}

        # Temporizador de mensagens transitórias
        self._msg_timer = QTimer(self)
        self._msg_timer.setSingleShot(True)
        self._msg_timer.timeout.connect(lambda: self.statusbar.set_message(""))

        self._build_ui()
        self._wire_signals()
        self._sync_ui_settings()
        self._update_statusbar()

        if initial_pdf:
            self.open_pdf(initial_pdf)

    # ── Construção da UI ────────────────────────────────────────────

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.toc_panel = TocPanel()
        self.toc_panel.hide()
        self.annots_panel = AnnotationsPanel()
        self.annots_panel.hide()
        self.canvas = PdfCanvas(self.settings)

        self.splitter.addWidget(self.toc_panel)
        self.splitter.addWidget(self.annots_panel)
        self.splitter.addWidget(self.canvas)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setStretchFactor(2, 1)
        root_layout.addWidget(self.splitter, stretch=1)

        self.statusbar = ZathStatusBar()
        root_layout.addWidget(self.statusbar)

        self.inputbar = VimInputBar()
        root_layout.addWidget(self.inputbar)

        # Overlays flutuantes (filhos do centralWidget para posicionamento livre)
        self.comment_overlay = CommentEditorOverlay(central)
        self.help_overlay = HelpOverlay(central)

    def _wire_signals(self) -> None:
        self.canvas.pageChanged.connect(lambda _: self._update_statusbar())
        self.canvas.zoomChanged.connect(lambda _: self._update_statusbar())
        self.canvas.linkActivated.connect(self._on_link_activated)
        self.canvas.annotationClicked.connect(self._on_annotation_clicked)
        self.canvas.mouseSelectionFinished.connect(self._on_mouse_selection)
        self.canvas.caretClicked.connect(self._on_caret_clicked)

        self.inputbar.submitted.connect(self._on_input_submitted)
        self.inputbar.cancelled.connect(self._on_input_cancelled)

        self.toc_panel.jumpRequested.connect(self._on_toc_jump)
        self.toc_panel.closed.connect(self._close_side_panels)

        self.annots_panel.jumpRequested.connect(self._on_annot_jump)
        self.annots_panel.editRequested.connect(self._on_annot_edit)
        self.annots_panel.deleteRequested.connect(self._on_annot_delete)
        self.annots_panel.colorCycleRequested.connect(self._on_annot_cycle_color)
        self.annots_panel.closed.connect(self._close_side_panels)

        self.comment_overlay.saved.connect(self._on_comment_saved)
        self.comment_overlay.cancelled.connect(self._on_comment_cancelled)

        self.help_overlay.closed.connect(self._on_help_closed)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_overlays()

    def _position_overlays(self) -> None:
        cw = self.centralWidget().width()
        ch = self.centralWidget().height()

        # Editor de comentário flutuante
        ew = min(560, max(340, int(cw * 0.52)))
        eh = min(310, max(230, int(ch * 0.36)))
        self.comment_overlay.setGeometry((cw - ew) // 2, max(24, (ch - eh) // 2 - 20), ew, eh)

        # Overlay de ajuda / info
        hw = min(920, max(480, int(cw * 0.78)))
        hh = min(680, max(360, int(ch * 0.80)))
        self.help_overlay.setGeometry((cw - hw) // 2, max(20, (ch - hh) // 2 - 10), hw, hh)

    def _sync_ui_settings(self) -> None:
        self.statusbar.setVisible(self.settings.show_statusbar and not self._presentation_mode)
        self.canvas.setStyleSheet(f"background-color: {self.settings.default_bg}; border: none;")
        self.statusbar.set_highlight_color(self.settings.highlight_color)

    # ── Status & Feedback ───────────────────────────────────────────

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.statusbar.set_mode(mode)

    def notify(self, msg: str, is_error: bool = False, timeout_ms: int = 3800) -> None:
        self.statusbar.set_message(msg, is_error=is_error)
        self._msg_timer.stop()
        if timeout_ms > 0:
            self._msg_timer.start(timeout_ms)

    def _update_pending_display(self) -> None:
        self.statusbar.set_pending(f"{self._count_buf}{self._pending}")

    def _update_statusbar(self) -> None:
        n_pages = self.doc.pageCount() if self.doc else 0
        if self.current_file is not None and n_pages > 0:
            title = str(self.doc.metaData(QPdfDocument.MetaDataField.Title) or "").strip()
            name = self.current_file.name
            info = f"{name} — {title}" if title and title != name else name
            self.statusbar.set_file_info(info)
            self.setWindowTitle(f"{name} — ZathVim")
            label = self.doc.pageLabel(self.canvas.current_page)
            self.statusbar.set_page(self.canvas.current_page + 1, n_pages, label)
        else:
            self.statusbar.set_file_info("Nenhum arquivo aberto")
            self.setWindowTitle("ZathVim")
            self.statusbar.set_page(0, 0)

        self.statusbar.set_zoom(self.canvas.zoom, self.canvas.adjust_mode)
        self.statusbar.set_highlight_color(self.settings.highlight_color)

        hl_only = sum(1 for h in self.state.highlights if not h.is_commented)
        sel_c = sum(1 for h in self.state.highlights if h.is_commented)
        page_c = len(self.state.page_comments)
        self.statusbar.set_annot_counts(hl_only, sel_c, page_c)

        flags: list[str] = []
        if self.settings.recolor:
            flags.append("DARK")
        if self.settings.dual_page:
            flags.append(f"2P:{self.settings.first_page_column}")
        if self.canvas.rotation:
            flags.append(f"{self.canvas.rotation}°")
        if not self.settings.show_annotations:
            flags.append("NOANN")
        self.statusbar.set_flags(" ".join(flags))

    def _refresh_annotations_views(self, select_id: str | None = None) -> None:
        self.canvas.viewport().update()
        if self.annots_panel.isVisible():
            self.annots_panel.refresh(self.state, select_id=select_id)
        self._update_statusbar()

    def _persist_if_auto(self) -> None:
        if self.current_file is not None and self.settings.auto_save:
            try:
                save_document_state(self.state, beside_pdf=self.settings.sidecar_beside_pdf)
            except OSError as exc:
                self.notify(f"Erro ao salvar sidecar: {exc}", is_error=True)

    def save_now(self) -> None:
        if self.current_file is None:
            self.notify("Nenhum PDF aberto.", is_error=True)
            return
        try:
            path = save_document_state(self.state, beside_pdf=self.settings.sidecar_beside_pdf)
            self.notify(f"Anotações salvas: {path.name}")
        except OSError as exc:
            self.notify(f"Erro ao salvar: {exc}", is_error=True)

    # ── Abertura & Recarga de PDF ───────────────────────────────────

    def open_pdf(self, path_str: str) -> bool:
        p = Path(path_str).expanduser()
        if not p.is_absolute():
            p = (Path.cwd() / p).resolve()
        else:
            p = p.resolve()

        if not p.exists():
            self.notify(f"Arquivo não encontrado: {p}", is_error=True)
            return False

        # Salva estado do arquivo anterior antes de trocar
        if self.current_file is not None:
            self._persist_if_auto()

        self.doc.close()
        err = self.doc.load(str(p))
        if err != QPdfDocument.Error.None_:
            self.notify(f"Falha ao abrir PDF ({err.name}): {p.name}", is_error=True)
            return False

        self.current_file = p
        self.settings.add_recent_file(str(p))
        self.settings.save()

        self.state = load_document_state(p, beside_pdf=self.settings.sidecar_beside_pdf)
        self.undo_stack.clear()
        self._jumplist.clear()
        self._jump_idx = -1
        self._search_query = ""
        self.canvas.set_document(self.doc, self.state)

        # Aplica ajuste inicial da janela ou restaura zoom salvo
        if self.settings.default_adjust in ("width", "best-fit"):
            self.canvas.set_adjust_mode(self.settings.default_adjust)
        if self.state.last_page > 0 and self.state.last_page < self.doc.pageCount():
            self.canvas.jump_to_page(self.state.last_page, self.state.last_rel_y)

        self.toc_panel.load_bookmarks(self.bookmark_model)
        self._refresh_annotations_views()
        self._push_jump_point()

        n_ann = len(self.state.highlights) + len(self.state.page_comments)
        if n_ann:
            self.notify(f"Aberto: {p.name} ({n_ann} anotações carregadas)")
        else:
            self.notify(f"Aberto: {p.name}")
        return True

    def reload_pdf(self) -> None:
        if self.current_file is None:
            return
        cur_page = self.canvas.current_page
        cur_rel_y = self.canvas.current_rel_y()
        self.save_now()
        self.doc.close()
        self.doc.load(str(self.current_file))
        self.canvas.clear_caches()
        self.canvas.rebuild_layout()
        self.canvas.jump_to_page(cur_page, cur_rel_y)
        self.toc_panel.load_bookmarks(self.bookmark_model)
        self._refresh_annotations_views()
        self.notify("Documento recarregado.")

    # ── Jumplist (Ctrl+o / Ctrl+i) ──────────────────────────────────

    def _push_jump_point(self) -> None:
        if self.doc.pageCount() == 0:
            return
        pt = (self.canvas.current_page, round(self.canvas.current_rel_y(), 3))
        if self._jumplist and 0 <= self._jump_idx < len(self._jumplist):
            if self._jumplist[self._jump_idx][0] == pt[0] and abs(self._jumplist[self._jump_idx][1] - pt[1]) < 0.08:
                return
            self._jumplist = self._jumplist[: self._jump_idx + 1]
        self._jumplist.append(pt)
        if len(self._jumplist) > 80:
            self._jumplist.pop(0)
        self._jump_idx = len(self._jumplist) - 1

    def _jump_back(self) -> None:
        if self._jump_idx <= 0:
            self.notify("Início do histórico de saltos.")
            return
        self._jump_idx -= 1
        p, ry = self._jumplist[self._jump_idx]
        self.canvas.jump_to_page(p, ry)

    def _jump_forward(self) -> None:
        if self._jump_idx + 1 >= len(self._jumplist):
            self.notify("Fim do histórico de saltos.")
            return
        self._jump_idx += 1
        p, ry = self._jumplist[self._jump_idx]
        self.canvas.jump_to_page(p, ry)

    # ── Despacho de Teclado (Core Vim Engine) ───────────────────────

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self.mode in ("INDEX", "ANNOTS", "COMMENT", "HELP", "COMMAND", "SEARCH"):
            super().keyPressEvent(event)
            return

        key = event.key()
        mods = event.modifiers()
        txt = event.text()

        # Atalhos globais de ajuda e abort
        if key == Qt.Key.Key_F1:
            self.show_help()
            return
        if key == Qt.Key.Key_F5:
            self.toggle_presentation()
            return
        if key == Qt.Key.Key_F11:
            self.toggle_fullscreen()
            return
        if key == Qt.Key.Key_Escape or (
            key == Qt.Key.Key_C and mods & Qt.KeyboardModifier.ControlModifier
        ) or (
            key == Qt.Key.Key_G and mods & Qt.KeyboardModifier.ControlModifier
        ):
            self._reset_to_normal(clear_search=False)
            return

        if self.mode == "HINT":
            self._handle_hint_key(event)
            return

        if self.mode == "MARK":
            if txt and len(txt) == 1:
                self.state.marks[txt] = Mark(
                    page=self.canvas.current_page,
                    rel_y=self.canvas.current_rel_y(),
                    rel_x=self.canvas.current_rel_x(),
                )
                self._persist_if_auto()
                self.notify(f"Marca '{txt}' definida na página {self.canvas.current_page + 1}.")
            self._reset_to_normal()
            return

        if self.mode == "JUMP":
            if txt and len(txt) == 1:
                if txt == "'":
                    self._jump_back()
                elif txt in self.state.marks:
                    mk = self.state.marks[txt]
                    self._push_jump_point()
                    self.canvas.jump_to_page(mk.page, mk.rel_y, mk.rel_x)
                    self._push_jump_point()
                    self.notify(f"Salto para marca '{txt}' (p.{mk.page + 1}).")
                else:
                    self.notify(f"Marca '{txt}' não definida.", is_error=True)
            self._reset_to_normal()
            return

        # Ctrl+combinações compartilhadas
        if mods & Qt.KeyboardModifier.ControlModifier:
            if self._handle_ctrl_key(key, mods):
                return

        if self.mode in ("CARET", "C-HL", "C-CMT", "VISUAL", "V-LINE", "V-HL", "V-CMT"):
            self._handle_visual_key(event)
            return

        self._handle_normal_key(event)

    def _reset_to_normal(self, clear_search: bool = False) -> None:
        self._count_buf = ""
        self._pending = ""
        self._visual_intent = "normal"
        self.canvas.stop_hints()
        self.canvas.visual_active = False
        self.canvas.caret_only = False
        self.canvas.caret_line_rect = None
        self.canvas.visual_color_override = None
        if clear_search:
            self.canvas.search_results = []
            self.canvas.search_active_index = -1
        self.canvas.viewport().update()
        self._update_pending_display()
        self.set_mode("NORMAL")
        self.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _consume_count(self, default: int = 1) -> int:
        if not self._count_buf:
            return default
        try:
            n = max(1, int(self._count_buf))
        except ValueError:
            n = default
        self._count_buf = ""
        self._update_pending_display()
        return n

    def _handle_ctrl_key(self, key: int, mods) -> bool:
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        vh = self.canvas.viewport().height()

        if key == Qt.Key.Key_D:
            self.canvas.scroll_by(0, vh * 0.5)
            return True
        if key == Qt.Key.Key_U:
            self.canvas.scroll_by(0, -vh * 0.5)
            return True
        if key == Qt.Key.Key_F:
            self.canvas.scroll_by(0, vh * 0.92)
            return True
        if key == Qt.Key.Key_B:
            self.canvas.scroll_by(0, -vh * 0.92)
            return True
        if key == Qt.Key.Key_O:
            self._jump_back()
            return True
        if key == Qt.Key.Key_I:
            self._jump_forward()
            return True
        if key == Qt.Key.Key_R:
            if shift:
                self.canvas.set_rotation(self.canvas.rotation - 90)
                self._update_statusbar()
            else:
                self.toggle_recolor()
            return True
        if key == Qt.Key.Key_N:
            self.settings.show_statusbar = not self.settings.show_statusbar
            self._sync_ui_settings()
            return True
        if key == Qt.Key.Key_M:
            self.settings.show_inputbar = not self.settings.show_inputbar
            self.notify(f"Inputbar: {'visível' if self.settings.show_inputbar else 'oculta'}")
            return True
        if key == Qt.Key.Key_L:
            self.canvas.search_results = []
            self.canvas.search_active_index = -1
            self.canvas.focused_annot_id = None
            self.canvas.viewport().update()
            self.notify("Destaques de busca limpos.")
            return True
        if key == Qt.Key.Key_P:
            self.print_document()
            return True
        if key == Qt.Key.Key_Q:
            self.close()
            return True
        if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_step(1)
            return True
        if key == Qt.Key.Key_Minus:
            self.zoom_step(-1)
            return True
        return False

    def _handle_normal_key(self, event: QKeyEvent) -> None:
        key = event.key()
        txt = event.text()
        mods = event.modifiers()

        # Se há prefixo pendente (ex: g, c, z, [, ], ,, Z)
        if self._pending:
            prefix = self._pending
            self._pending = ""
            self._handle_normal_chord(prefix, txt, key)
            self._update_pending_display()
            return

        # Acúmulo de contador numérico (ex: 12j, 5G, 150=)
        if txt and txt.isdigit():
            if txt != "0" or self._count_buf:
                self._count_buf += txt
                self._update_pending_display()
                return

        # Verifica atalhos customizados (:map)
        if txt and txt in self.settings.custom_maps:
            mapped = self.settings.custom_maps[txt]
            self.execute_command(mapped.lstrip(":"))
            return

        # Teclas especiais (setas, PageUp/Down, Tab, Space, Home/End)
        if key == Qt.Key.Key_Tab:
            self.toggle_toc()
            return
        if key == Qt.Key.Key_Space:
            vh = self.canvas.viewport().height()
            count = self._consume_count(1)
            delta = -vh * 0.92 * count if (mods & Qt.KeyboardModifier.ShiftModifier) else vh * 0.92 * count
            self.canvas.scroll_by(0, delta)
            return
        if key == Qt.Key.Key_Down:
            self.canvas.scroll_by(0, self.settings.scroll_step * self._consume_count(1))
            return
        if key == Qt.Key.Key_Up:
            self.canvas.scroll_by(0, -self.settings.scroll_step * self._consume_count(1))
            return
        if key == Qt.Key.Key_Right:
            self.canvas.scroll_by(self.settings.scroll_hstep * self._consume_count(1), 0)
            return
        if key == Qt.Key.Key_Left:
            self.canvas.scroll_by(-self.settings.scroll_hstep * self._consume_count(1), 0)
            return
        if key == Qt.Key.Key_PageDown:
            self._move_page(self._consume_count(1))
            return
        if key == Qt.Key.Key_PageUp:
            self._move_page(-self._consume_count(1))
            return
        if key == Qt.Key.Key_Home:
            self._push_jump_point()
            self.canvas.jump_to_page(0, 0.0)
            return
        if key == Qt.Key.Key_End:
            self._push_jump_point()
            if self.doc.pageCount() > 0:
                self.canvas.jump_to_page(self.doc.pageCount() - 1, 0.0)
            return

        # Prefixos de chord Vim / Zathura / novas funções
        if txt in ("g", "c", "z", "[", "]", ",", "Z"):
            self._pending = txt
            self._update_pending_display()
            return

        # Navegação Zathura
        if txt == "j":
            self.canvas.scroll_by(0, self.settings.scroll_step * self._consume_count(1))
        elif txt == "k":
            self.canvas.scroll_by(0, -self.settings.scroll_step * self._consume_count(1))
        elif txt == "h":
            self.canvas.scroll_by(-self.settings.scroll_hstep * self._consume_count(1), 0)
        elif txt == "l":
            self.canvas.scroll_by(self.settings.scroll_hstep * self._consume_count(1), 0)
        elif txt == "J":
            self._move_page(self._consume_count(1))
        elif txt == "K":
            self._move_page(-self._consume_count(1))
        elif txt == "H":
            self.canvas.jump_to_page(self.canvas.current_page, 0.0)
        elif txt == "L":
            self.canvas.scroll_to_page_bottom(self.canvas.current_page)
        elif txt == "G":
            if self.doc.pageCount() == 0:
                return
            self._push_jump_point()
            if self._count_buf:
                page = self._consume_count(1) - 1
                self.canvas.jump_to_page(page, 0.0)
            else:
                self.canvas.jump_to_page(self.doc.pageCount() - 1, 0.0)
            self._push_jump_point()
        elif txt == "m":
            self._count_buf = ""
            self._update_pending_display()
            self.set_mode("MARK")
            self.notify("Marca: pressione uma tecla (a-z, A-Z, 0-9)...", timeout_ms=2500)
        elif txt == "'":
            self._count_buf = ""
            self._update_pending_display()
            self.set_mode("JUMP")
            self.notify("Ir para marca: pressione uma tecla...", timeout_ms=2500)

        # Zoom & Visualização Zathura
        elif txt == "+":
            self.zoom_step(self._consume_count(1))
        elif txt == "=":
            if self._count_buf:
                pct = self._consume_count(100)
                self.canvas.set_zoom(pct / 100.0)
            else:
                self.zoom_step(1)
        elif txt == "-":
            self.zoom_step(-self._consume_count(1))
        elif txt == "a":
            self.canvas.set_adjust_mode("best-fit")
            self.notify("Ajustado à janela (best-fit).")
        elif txt == "s":
            self.canvas.set_adjust_mode("width")
            self.notify("Ajustado à largura (fit-width).")
        elif txt == "r":
            steps = self._consume_count(1)
            self.canvas.set_rotation(self.canvas.rotation + 90 * steps)
            self._update_statusbar()
            self.notify(f"Rotação: {self.canvas.rotation}°")
        elif txt == "R":
            self.reload_pdf()
        elif txt == "d":
            self.toggle_dual_page()

        # Links (hints), Busca, Comando
        elif txt == "f":
            self._start_hints(display_only=False)
        elif txt == "F":
            self._start_hints(display_only=True)
        elif txt == "/":
            self._open_inputbar("/")
        elif txt == "?":
            self._open_inputbar("?")
        elif txt == ":":
            self._open_inputbar(":")
        elif txt == "n":
            self._step_search(self._search_direction * self._consume_count(1))
        elif txt == "N":
            self._step_search(-self._search_direction * self._consume_count(1))

        # Cursor livre / Seleção Visual (highlight / comentário por seleção)
        elif txt == "v":
            self.enter_caret_mode(line_mode=False, intent="normal")
        elif txt == "V":
            self.enter_caret_mode(line_mode=True, intent="normal")

        # Undo / Redo de anotações
        elif txt == "u":
            lbl = self.undo_stack.undo(self.state)
            if lbl:
                self._persist_if_auto()
                self._refresh_annotations_views()
                self.notify(f"Desfeito: {lbl}")
            else:
                self.notify("Nada para desfazer.")
        elif txt == "U":
            lbl = self.undo_stack.redo(self.state)
            if lbl:
                self._persist_if_auto()
                self._refresh_annotations_views()
                self.notify(f"Refeito: {lbl}")
            else:
                self.notify("Nada para refazer.")

        # Sair
        elif txt == "q":
            if self.toc_panel.isVisible() or self.annots_panel.isVisible():
                self._close_side_panels()
            else:
                self.close()

    def _handle_normal_chord(self, prefix: str, txt: str, key: int) -> None:
        if prefix == "g":
            if txt == "g":
                self._push_jump_point()
                if self._count_buf:
                    page = self._consume_count(1) - 1
                    self.canvas.jump_to_page(page, 0.0)
                else:
                    self.canvas.jump_to_page(0, 0.0)
                self._push_jump_point()
            elif txt == "r":
                self.canvas.set_rotation(self.canvas.rotation - 90)
                self._update_statusbar()
                self.notify(f"Rotação: {self.canvas.rotation}°")
            elif txt == "h":
                self._jump_annotation(1, "highlight")
            elif txt == "H":
                self._jump_annotation(-1, "highlight")
            elif txt == "c":
                self._jump_annotation(1, "comment")
            elif txt == "C":
                self._jump_annotation(-1, "comment")
            elif txt == "p":
                self._jump_annotation(1, "page_comment")
            elif txt == "P":
                self._jump_annotation(-1, "page_comment")
            elif txt == "?":
                self.show_help()
            elif txt == "v":
                if self._last_caret is not None and self._last_caret[0] < self.doc.pageCount():
                    lp, li = self._last_caret
                    self.canvas.jump_to_page(lp, 0.0)
                    self.enter_caret_mode(line_mode=False, intent="normal", page=lp, cursor=li)
                else:
                    self.enter_caret_mode(line_mode=False, intent="normal")

        elif prefix == "c":
            if txt in ("p", "c"):
                self.open_page_comment_editor(create_new=False)
            elif txt == "P":
                self.open_page_comment_editor(create_new=True)
            elif txt == "s":
                self.enter_caret_mode(line_mode=False, intent="comment")
            elif txt == "h":
                self.enter_caret_mode(line_mode=False, intent="highlight")
            elif txt in ("a", "l"):
                self.toggle_annots_panel()
            elif txt == "d":
                self.delete_page_comments_current()
            elif txt == "e":
                self.edit_nearest_annotation_on_page()

        elif prefix == "z":
            if txt in ("I", "i"):
                self.zoom_step(1)
            elif txt in ("O", "o"):
                self.zoom_step(-1)
            elif txt == "0":
                self.canvas.set_zoom(1.0)
                self.notify("Zoom: 100%")

        elif prefix == "]":
            if txt == "h":
                self._jump_annotation(1, "highlight")
            elif txt == "c":
                self._jump_annotation(1, "comment")
            elif txt == "p":
                self._jump_annotation(1, "page_comment")
            elif txt == "a":
                self._jump_annotation(1, "all")

        elif prefix == "[":
            if txt == "h":
                self._jump_annotation(-1, "highlight")
            elif txt == "c":
                self._jump_annotation(-1, "comment")
            elif txt == "p":
                self._jump_annotation(-1, "page_comment")
            elif txt == "a":
                self._jump_annotation(-1, "all")

        elif prefix == ",":
            if txt == "h":
                self.enter_caret_mode(line_mode=False, intent="highlight")
            elif txt == "p":
                self.open_page_comment_editor(create_new=False)
            elif txt == "P":
                self.open_page_comment_editor(create_new=True)
            elif txt == "c":
                self.enter_caret_mode(line_mode=False, intent="comment")
            elif txt == "a":
                self.toggle_annots_panel()
            elif txt == "l":
                self.settings.show_annotations = not self.settings.show_annotations
                self._refresh_annotations_views()
                self.notify(f"Anotações na tela: {'visíveis' if self.settings.show_annotations else 'ocultas'}")
            elif txt == "s":
                self.highlight_search_matches_on_page()
            elif txt == "e":
                self._export_pdf_default()
            elif txt == "m":
                self._export_md_default()
            elif txt in "123456":
                self.set_highlight_color(HIGHLIGHT_COLOR_ORDER[int(txt) - 1])

        elif prefix == "Z":
            if txt in ("Z", "Q"):
                if txt == "Z":
                    self._persist_if_auto()
                self.close()

    # ── Modo Caret (cursor livre) e Modo Visual (seleção) ───────────

    def _initial_caret_index(self, page: int, pti) -> int:
        # Se houver uma ocorrência de busca ativa nesta página, posiciona o cursor nela!
        if 0 <= self.canvas.search_active_index < len(self.canvas.search_results):
            sp, srects = self.canvas.search_results[self.canvas.search_active_index]
            if sp == page and srects:
                hit = pti.hit_test(float(srects[0].left()) + 1.0, float(srects[0].center().y()))
                if hit is not None:
                    return hit
        return pti.first_visible_index(self.canvas.page_top_pdf_y(page))

    def enter_caret_mode(
        self,
        line_mode: bool = False,
        intent: str = "normal",
        page: int | None = None,
        cursor: int | None = None,
    ) -> None:
        """Posiciona um cursor livre na página sem ancorar seleção."""
        if self.doc.pageCount() == 0:
            self.notify("Nenhum PDF aberto.", is_error=True)
            return

        target_page = self.canvas.current_page if page is None else page
        pti = self.canvas.page_text_index(target_page)
        if pti is None or pti.length == 0:
            self.notify(f"Página {target_page + 1} não possui camada de texto selecionável.", is_error=True)
            return

        if cursor is None:
            cursor = self._initial_caret_index(target_page, pti)

        self._count_buf = ""
        self._pending = ""
        self._visual_intent = intent
        self.canvas.visual_active = True
        self.canvas.caret_only = True
        self.canvas.visual_line_mode = line_mode
        self.canvas.visual_page = target_page
        self.canvas.visual_cursor = pti.clamp_index(cursor)
        self.canvas.visual_anchor = self.canvas.visual_cursor
        self.canvas.visual_rects = []
        self.canvas.visual_color_override = self.settings.highlight_color
        self._last_caret = (target_page, self.canvas.visual_cursor)

        if intent == "highlight":
            self.set_mode("C-HL")
        elif intent == "comment":
            self.set_mode("C-CMT")
        else:
            self.set_mode("CARET")

        self._update_visual_geometry()
        hints = {
            "normal": "CARET: hjkl/wbe/0$/clique • v/V iniciar seleção • m destacar palavra • Esc sair",
            "highlight": "CARET HL: mova o cursor até o início e pressione v/V • m destaca palavra",
            "comment": "CARET CMT: mova o cursor até o início e pressione v/V • c comenta palavra",
        }
        self.notify(hints.get(intent, hints["normal"]), timeout_ms=5000)

    def _anchor_selection_at_caret(self, line_mode: bool | None = None) -> None:
        self.canvas.caret_only = False
        self.canvas.caret_line_rect = None
        if line_mode is not None:
            self.canvas.visual_line_mode = line_mode
        self.canvas.visual_anchor = self.canvas.visual_cursor
        if self.canvas.visual_line_mode:
            self.set_mode("V-LINE")
        elif self._visual_intent == "highlight":
            self.set_mode("V-HL")
        elif self._visual_intent == "comment":
            self.set_mode("V-CMT")
        else:
            self.set_mode("VISUAL")
        self._update_visual_geometry()
        self.notify("VISUAL: estenda e use m/Enter highlight • c comentar • y copiar • Space mover início", timeout_ms=4500)

    def enter_visual_mode(
        self,
        line_mode: bool = False,
        intent: str = "normal",
        page: int | None = None,
        anchor: int | None = None,
        cursor: int | None = None,
    ) -> None:
        if self.doc.pageCount() == 0:
            self.notify("Nenhum PDF aberto.", is_error=True)
            return

        target_page = self.canvas.current_page if page is None else page
        pti = self.canvas.page_text_index(target_page)
        if pti is None or pti.length == 0:
            self.notify(f"Página {target_page + 1} não possui camada de texto selecionável.", is_error=True)
            return

        if anchor is None or cursor is None:
            start_idx = self._initial_caret_index(target_page, pti)
            anchor, cursor = start_idx, start_idx

        self._count_buf = ""
        self._pending = ""
        self._visual_intent = intent
        self.canvas.visual_active = True
        self.canvas.caret_only = False
        self.canvas.caret_line_rect = None
        self.canvas.visual_line_mode = line_mode
        self.canvas.visual_page = target_page
        self.canvas.visual_anchor = pti.clamp_index(anchor)
        self.canvas.visual_cursor = pti.clamp_index(cursor)
        self.canvas.visual_color_override = self.settings.highlight_color
        self._last_caret = (target_page, self.canvas.visual_cursor)

        if line_mode:
            self.set_mode("V-LINE")
        elif intent == "highlight":
            self.set_mode("V-HL")
        elif intent == "comment":
            self.set_mode("V-CMT")
        else:
            self.set_mode("VISUAL")

        self._update_visual_geometry()
        hints = {
            "normal": "VISUAL: hjkl/wbe/0$ mover • m/H highlight • c comentar • y copiar • Esc sair",
            "highlight": "VISUAL HL: selecione e pressione Enter/m para destacar • t cor • Esc sair",
            "comment": "VISUAL CMT: selecione e pressione Enter/c para comentar • t cor • Esc sair",
        }
        self.notify(hints.get(intent, hints["normal"]), timeout_ms=5000)

    def _on_caret_clicked(self, page: int, idx: int) -> None:
        if not self.canvas.visual_active or not self.canvas.caret_only:
            return
        self.canvas.visual_page = page
        self.canvas.visual_cursor = idx
        self.canvas.visual_anchor = idx
        self._last_caret = (page, idx)
        self._update_visual_geometry()

    def _update_visual_geometry(self) -> None:
        pti = self.canvas.page_text_index(self.canvas.visual_page)
        if pti is None:
            return
        self._last_caret = (self.canvas.visual_page, self.canvas.visual_cursor)
        cr = pti.char_rect(self.canvas.visual_cursor)
        self.canvas.visual_caret_rect = cr
        if cr is not None:
            self.canvas.ensure_pdf_rect_visible(self.canvas.visual_page, cr)

        if self.canvas.caret_only:
            self.canvas.visual_rects = []
            if self.canvas.visual_line_mode and pti.lines:
                line = pti.lines[pti.line_index_for(self.canvas.visual_cursor)]
                self.canvas.caret_line_rect = [
                    line.x_left,
                    line.y_top,
                    max(1.0, line.x_right - line.x_left),
                    max(1.0, line.y_bottom - line.y_top),
                ]
            else:
                self.canvas.caret_line_rect = None
            li = pti.line_index_for(self.canvas.visual_cursor) + 1
            self.statusbar.set_pending(f"L{li} C{self.canvas.visual_cursor}")
            self.canvas.viewport().update()
            return

        text, _, _, rects = pti.selection_data(
            self.canvas.visual_anchor,
            self.canvas.visual_cursor,
            line_mode=self.canvas.visual_line_mode,
        )
        self.canvas.visual_rects = rects
        self.canvas.viewport().update()
        short = " ".join(text.split())
        if len(short) > 36:
            short = short[:33] + "..."
        if short:
            self.statusbar.set_pending(f"\"{short}\"")

    def _handle_visual_key(self, event: QKeyEvent) -> None:
        key = event.key()
        txt = event.text()
        pti = self.canvas.page_text_index(self.canvas.visual_page)
        if pti is None:
            self._reset_to_normal()
            return

        # Sub-comandos pendentes (g, i, f, F)
        if self._pending:
            prefix = self._pending
            self._pending = ""
            self._update_pending_display()
            count = self._consume_count(1)
            if prefix == "g" and txt == "g":
                self.canvas.visual_cursor = pti.doc_start()
                self._update_visual_geometry()
            elif prefix == "i":
                if txt == "w":
                    lo, hi = pti.inner_word(self.canvas.visual_cursor)
                    self.canvas.visual_anchor, self.canvas.visual_cursor = lo, hi
                    if self.canvas.caret_only:
                        self._anchor_selection_at_caret(line_mode=False)
                        self.canvas.visual_anchor, self.canvas.visual_cursor = lo, hi
                    self._update_visual_geometry()
                elif txt == "l":
                    lo, hi = pti.inner_line(self.canvas.visual_cursor)
                    self.canvas.visual_anchor, self.canvas.visual_cursor = lo, hi
                    if self.canvas.caret_only:
                        self._anchor_selection_at_caret(line_mode=False)
                        self.canvas.visual_anchor, self.canvas.visual_cursor = lo, hi
                    self._update_visual_geometry()
            elif prefix == "f" and txt:
                self.canvas.visual_cursor = pti.find_char_forward(self.canvas.visual_cursor, txt, count)
                self._update_visual_geometry()
            elif prefix == "F" and txt:
                self.canvas.visual_cursor = pti.find_char_backward(self.canvas.visual_cursor, txt, count)
                self._update_visual_geometry()
            return

        # Contador numérico
        if txt and txt.isdigit() and (txt != "0" or self._count_buf):
            self._count_buf += txt
            self._update_pending_display()
            return

        # Movimentos de cursor (comuns entre CARET e VISUAL)
        if txt == "l" or key == Qt.Key.Key_Right:
            self.canvas.visual_cursor = pti.next_char(self.canvas.visual_cursor, self._consume_count(1))
            self._update_visual_geometry()
        elif txt == "h" or key == Qt.Key.Key_Left:
            self.canvas.visual_cursor = pti.prev_char(self.canvas.visual_cursor, self._consume_count(1))
            self._update_visual_geometry()
        elif txt == "j" or key == Qt.Key.Key_Down:
            self.canvas.visual_cursor = pti.line_move(self.canvas.visual_cursor, self._consume_count(1))
            self._update_visual_geometry()
        elif txt == "k" or key == Qt.Key.Key_Up:
            self.canvas.visual_cursor = pti.line_move(self.canvas.visual_cursor, -self._consume_count(1))
            self._update_visual_geometry()
        elif txt == "w":
            self.canvas.visual_cursor = pti.next_word(self.canvas.visual_cursor, self._consume_count(1))
            self._update_visual_geometry()
        elif txt == "b":
            self.canvas.visual_cursor = pti.prev_word(self.canvas.visual_cursor, self._consume_count(1))
            self._update_visual_geometry()
        elif txt == "e":
            self.canvas.visual_cursor = pti.word_end(self.canvas.visual_cursor, self._consume_count(1))
            self._update_visual_geometry()
        elif txt == "0":
            self.canvas.visual_cursor = pti.line_start(self.canvas.visual_cursor)
            self._update_visual_geometry()
        elif txt == "^":
            self.canvas.visual_cursor = pti.line_first_nonblank(self.canvas.visual_cursor)
            self._update_visual_geometry()
        elif txt == "$":
            self.canvas.visual_cursor = pti.line_end(self.canvas.visual_cursor)
            self._update_visual_geometry()
        elif txt == "G":
            self.canvas.visual_cursor = pti.doc_end()
            self._update_visual_geometry()
        elif txt in ("g", "i", "f", "F"):
            self._pending = txt
            self._update_pending_display()
        elif txt == "J":
            np = min(self.doc.pageCount() - 1, self.canvas.visual_page + 1)
            self.canvas.jump_to_page(np, 0.0)
            self.enter_caret_mode(line_mode=self.canvas.visual_line_mode, intent=self._visual_intent, page=np)
        elif txt == "K":
            pp = max(0, self.canvas.visual_page - 1)
            self.canvas.jump_to_page(pp, 0.0)
            self.enter_caret_mode(line_mode=self.canvas.visual_line_mode, intent=self._visual_intent, page=pp)
        elif txt == "t":
            self.cycle_highlight_color()
            self.canvas.visual_color_override = self.settings.highlight_color
            self.canvas.viewport().update()

        # Transições CARET ↔ VISUAL e ações
        elif self.canvas.caret_only:
            if txt == "v" or key == Qt.Key.Key_Space:
                self._anchor_selection_at_caret(line_mode=self.canvas.visual_line_mode)
            elif txt == "V":
                self._anchor_selection_at_caret(line_mode=True)
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._anchor_selection_at_caret(line_mode=self.canvas.visual_line_mode)
            elif txt in ("m", "H"):
                # Destaca rapidamente a palavra sob o cursor!
                lo, hi = pti.inner_word(self.canvas.visual_cursor)
                self.canvas.visual_anchor, self.canvas.visual_cursor = lo, hi
                self.canvas.caret_only = False
                self._commit_visual_highlight(open_comment=False)
            elif txt == "c":
                self._visual_intent = "comment"
                self._anchor_selection_at_caret(line_mode=False)
            elif txt == "e":
                self._edit_highlight_at_cursor()
            elif txt == "d":
                self._delete_highlights_at_cursor()
            elif txt == "y":
                lo, hi = pti.inner_word(self.canvas.visual_cursor)
                self.canvas.visual_anchor, self.canvas.visual_cursor = lo, hi
                self._yank_visual_selection()
        else:
            if txt == "o":
                self.canvas.visual_anchor, self.canvas.visual_cursor = (
                    self.canvas.visual_cursor,
                    self.canvas.visual_anchor,
                )
                self._update_visual_geometry()
            elif txt == "v" or key == Qt.Key.Key_Space:
                # Solta a âncora mantendo o cursor exatamente onde está!
                self.enter_caret_mode(
                    line_mode=False,
                    intent=self._visual_intent,
                    page=self.canvas.visual_page,
                    cursor=self.canvas.visual_cursor,
                )
            elif txt == "V":
                self.canvas.visual_line_mode = not self.canvas.visual_line_mode
                self.set_mode("V-LINE" if self.canvas.visual_line_mode else "VISUAL")
                self._update_visual_geometry()
            elif txt == "y":
                self._yank_visual_selection()
            elif txt in ("m", "H"):
                self._commit_visual_highlight(open_comment=False)
            elif txt == "c":
                self._commit_visual_highlight(open_comment=True)
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._commit_visual_highlight(open_comment=(self._visual_intent == "comment"))
            elif txt == "d":
                self._delete_highlights_overlapping_selection()

    def _edit_highlight_at_cursor(self) -> None:
        cr = self.canvas.visual_caret_rect
        if cr is None:
            return
        for hl in self.state.highlights_on_page(self.canvas.visual_page):
            if any(_rects_overlap(hr, cr) for hr in hl.rects):
                self._reset_to_normal()
                self._open_edit_highlight(hl)
                return
        self.notify("Nenhum highlight sob o cursor.")

    def _delete_highlights_at_cursor(self) -> None:
        cr = self.canvas.visual_caret_rect
        if cr is None:
            return
        to_remove = [
            h.id
            for h in self.state.highlights_on_page(self.canvas.visual_page)
            if any(_rects_overlap(hr, cr) for hr in h.rects)
        ]
        if not to_remove:
            self.notify("Nenhum highlight sob o cursor.")
            return
        self.undo_stack.push("remover highlight", self.state)
        rm_set = set(to_remove)
        self.state.highlights = [h for h in self.state.highlights if h.id not in rm_set]
        self._persist_if_auto()
        self._refresh_annotations_views()
        self.notify(f"{len(to_remove)} highlight(s) removido(s).")

    def _yank_visual_selection(self) -> None:
        pti = self.canvas.page_text_index(self.canvas.visual_page)
        if pti is None:
            return
        text, _, _, _ = pti.selection_data(
            self.canvas.visual_anchor, self.canvas.visual_cursor, self.canvas.visual_line_mode
        )
        QGuiApplication.clipboard().setText(text)
        self._reset_to_normal()
        self.notify(f"Copiado ({len(text)} caracteres).")

    def _commit_visual_highlight(self, open_comment: bool = False) -> None:
        page = self.canvas.visual_page
        pti = self.canvas.page_text_index(page)
        if pti is None:
            self._reset_to_normal()
            return
        text, start, end, rects = pti.selection_data(
            self.canvas.visual_anchor,
            self.canvas.visual_cursor,
            line_mode=self.canvas.visual_line_mode,
        )
        if not text.strip() or not rects:
            self.notify("Seleção vazia.", is_error=True)
            return

        color = self.canvas.visual_color_override or self.settings.highlight_color
        self._reset_to_normal()

        if open_comment:
            self.set_mode("COMMENT")
            self.comment_overlay.open_editor(
                title=f"Comentário por Seleção — Página {page + 1}",
                initial_text="",
                color=color,
                quote=text,
                context={
                    "kind": "new_selection_comment",
                    "page": page,
                    "start_index": start,
                    "end_index": end,
                    "text": text,
                    "rects": rects,
                },
            )
        else:
            self.undo_stack.push("highlight", self.state)
            hl = Highlight(
                page=page,
                start_index=start,
                end_index=end,
                text=text,
                rects=rects,
                color=color,
            )
            self.state.highlights.append(hl)
            self.canvas.focused_annot_id = hl.id
            self._persist_if_auto()
            self._refresh_annotations_views(select_id=hl.id)
            label = HIGHLIGHT_COLOR_LABELS.get(color, color)
            self.notify(f"Highlight criado ({label}) na página {page + 1}.")

    def _delete_highlights_overlapping_selection(self) -> None:
        page = self.canvas.visual_page
        rects = self.canvas.visual_rects
        if not rects:
            return
        to_remove = [
            h.id
            for h in self.state.highlights_on_page(page)
            if any(_rects_overlap(hr, sr) for hr in h.rects for sr in rects)
        ]
        if not to_remove:
            self.notify("Nenhum highlight sob a seleção.")
            return
        self.undo_stack.push("remover highlight", self.state)
        rm_set = set(to_remove)
        self.state.highlights = [h for h in self.state.highlights if h.id not in rm_set]
        self._persist_if_auto()
        self._reset_to_normal()
        self._refresh_annotations_views()
        self.notify(f"{len(to_remove)} highlight(s) removido(s).")

    def _on_mouse_selection(self, page: int, anchor: int, cursor: int) -> None:
        self._last_visual_selection = (page, anchor, cursor)
        self.enter_visual_mode(line_mode=False, intent="normal", page=page, anchor=anchor, cursor=cursor)
        self.notify("Seleção: m/H highlight • c comentar • y copiar • Esc cancelar", timeout_ms=4500)

    # ── Comentários por Página & Edição ─────────────────────────────

    def open_page_comment_editor(self, create_new: bool = False) -> None:
        if self.doc.pageCount() == 0:
            self.notify("Nenhum PDF aberto.", is_error=True)
            return
        page = self.canvas.current_page
        existing = self.state.page_comments_on_page(page)

        if existing and not create_new:
            pc = existing[0]
            self.set_mode("COMMENT")
            self.comment_overlay.open_editor(
                title=f"Editar Comentário da Página {page + 1}",
                initial_text=pc.text,
                color=pc.color,
                context={"kind": "edit_page_comment", "id": pc.id},
            )
        else:
            self.set_mode("COMMENT")
            self.comment_overlay.open_editor(
                title=f"Novo Comentário — Página {page + 1}",
                initial_text="",
                color="blue",
                context={"kind": "new_page_comment", "page": page},
            )

    def delete_page_comments_current(self) -> None:
        page = self.canvas.current_page
        existing = self.state.page_comments_on_page(page)
        if not existing:
            self.notify(f"Página {page + 1} não possui comentários.")
            return
        self.undo_stack.push("remover comentário de página", self.state)
        self.state.page_comments = [c for c in self.state.page_comments if c.page != page]
        self._persist_if_auto()
        self._refresh_annotations_views()
        self.notify(f"{len(existing)} comentário(s) da página {page + 1} removido(s).")

    def edit_nearest_annotation_on_page(self) -> None:
        page = self.canvas.current_page
        fid = self.canvas.focused_annot_id
        if fid:
            hl = self.state.find_highlight(fid)
            if hl and hl.page == page:
                self._open_edit_highlight(hl)
                return
            pc = self.state.find_page_comment(fid)
            if pc and pc.page == page:
                self._open_edit_page_comment(pc)
                return

        hls = self.state.highlights_on_page(page)
        if hls:
            self._open_edit_highlight(hls[0])
            return
        pcs = self.state.page_comments_on_page(page)
        if pcs:
            self._open_edit_page_comment(pcs[0])
            return
        self.notify(f"Nenhuma anotação na página {page + 1}.")

    def _open_edit_highlight(self, hl: Highlight) -> None:
        self.canvas.focused_annot_id = hl.id
        self.set_mode("COMMENT")
        self.comment_overlay.open_editor(
            title=f"Comentário por Seleção — Página {hl.page + 1}",
            initial_text=hl.comment,
            color=hl.color,
            quote=hl.text,
            context={"kind": "edit_highlight", "id": hl.id},
        )

    def _open_edit_page_comment(self, pc: PageComment) -> None:
        self.canvas.focused_annot_id = pc.id
        self.set_mode("COMMENT")
        self.comment_overlay.open_editor(
            title=f"Comentário da Página {pc.page + 1}",
            initial_text=pc.text,
            color=pc.color,
            context={"kind": "edit_page_comment", "id": pc.id},
        )

    def _on_comment_saved(self, text: str, color: str) -> None:
        ctx = self.comment_overlay.context
        kind = ctx.get("kind")
        now = datetime.now().isoformat(timespec="seconds")

        if kind == "new_page_comment":
            if text:
                self.undo_stack.push("comentário de página", self.state)
                pc = PageComment(page=ctx["page"], text=text, color=color)
                self.state.page_comments.append(pc)
                self.canvas.focused_annot_id = pc.id
                self._persist_if_auto()
                self._refresh_annotations_views(select_id=pc.id)
                self.notify(f"Comentário salvo na página {pc.page + 1}.")
            else:
                self.notify("Comentário vazio descartado.")

        elif kind == "edit_page_comment":
            pc = self.state.find_page_comment(ctx["id"])
            if pc:
                self.undo_stack.push("editar comentário de página", self.state)
                if text:
                    pc.text = text
                    pc.color = color
                    pc.updated_at = now
                    self.notify(f"Comentário da página {pc.page + 1} atualizado.")
                else:
                    self.state.page_comments = [c for c in self.state.page_comments if c.id != pc.id]
                    self.notify(f"Comentário da página {pc.page + 1} removido.")
                self._persist_if_auto()
                self._refresh_annotations_views(select_id=pc.id)

        elif kind == "new_selection_comment":
            self.undo_stack.push("comentário por seleção", self.state)
            hl = Highlight(
                page=ctx["page"],
                start_index=ctx["start_index"],
                end_index=ctx["end_index"],
                text=ctx["text"],
                rects=ctx["rects"],
                color=color,
                comment=text,
            )
            self.state.highlights.append(hl)
            self.canvas.focused_annot_id = hl.id
            self._persist_if_auto()
            self._refresh_annotations_views(select_id=hl.id)
            if text:
                self.notify(f"Comentário por seleção salvo (p.{hl.page + 1}).")
            else:
                self.notify(f"Highlight criado sem comentário (p.{hl.page + 1}).")

        elif kind == "edit_highlight":
            hl = self.state.find_highlight(ctx["id"])
            if hl:
                self.undo_stack.push("editar anotação", self.state)
                hl.comment = text
                hl.color = color
                hl.updated_at = now
                self._persist_if_auto()
                self._refresh_annotations_views(select_id=hl.id)
                self.notify(f"Anotação atualizada (p.{hl.page + 1}).")

        self._restore_focus_after_overlay()

    def _on_comment_cancelled(self) -> None:
        self.comment_overlay.hide()
        self.notify("Edição cancelada.")
        self._restore_focus_after_overlay()

    def _restore_focus_after_overlay(self) -> None:
        if self.annots_panel.isVisible():
            self.set_mode("ANNOTS")
            self.annots_panel.focus_panel()
        else:
            self.set_mode("NORMAL")
            self.setFocus(Qt.FocusReason.ShortcutFocusReason)

    # ── Navegação entre Anotações (]h/[h, ]c/[c, ]p/[p, ]a/[a) ──────

    def _jump_annotation(self, direction: int, scope: str) -> None:
        items: list[tuple[int, str, str, list[float] | None]] = []
        for kind, obj in self.state.all_annotations_sorted():
            if scope == "highlight" and not isinstance(obj, Highlight):
                continue
            if scope == "page_comment" and not isinstance(obj, PageComment):
                continue
            if scope == "comment":
                if isinstance(obj, Highlight) and not obj.is_commented:
                    continue
            if isinstance(obj, PageComment):
                items.append((obj.page, "page_comment", obj.id, None))
            else:
                x, y, w, h = obj.bounding_rect()
                items.append((obj.page, kind, obj.id, [x, y, w, h]))

        if not items:
            labels = {
                "highlight": "highlight",
                "comment": "comentário",
                "page_comment": "comentário de página",
                "all": "anotação",
            }
            self.notify(f"Nenhum(a) {labels.get(scope, 'anotação')} neste documento.")
            return

        cur_id = self.canvas.focused_annot_id
        ids = [it[2] for it in items]
        if cur_id in ids:
            idx = (ids.index(cur_id) + direction) % len(items)
        else:
            cur_p = self.canvas.current_page
            if direction > 0:
                idx = next((i for i, it in enumerate(items) if it[0] >= cur_p), 0)
            else:
                idx = next((i for i in range(len(items) - 1, -1, -1) if items[i][0] <= cur_p), len(items) - 1)

        page, kind, aid, rect = items[idx]
        self._push_jump_point()
        self.canvas.focused_annot_id = aid
        if rect is not None:
            self.canvas.jump_to_page(page, max(0.0, (rect[1] - 40.0) / max(1.0, self.doc.pagePointSize(page).height())))
            self.canvas.ensure_pdf_rect_visible(page, rect)
        else:
            self.canvas.jump_to_page(page, 0.0)
        self._refresh_annotations_views(select_id=aid)

        if kind == "page_comment":
            pc = self.state.find_page_comment(aid)
            preview = " ".join((pc.text if pc else "").split())[:60]
            self.notify(f"[{idx + 1}/{len(items)}] Página {page + 1}: {preview}")
        else:
            hl = self.state.find_highlight(aid)
            if hl and hl.is_commented:
                self.notify(f"[{idx + 1}/{len(items)}] P{page + 1} (coment.): {hl.comment[:55]}")
            elif hl:
                self.notify(f"[{idx + 1}/{len(items)}] P{page + 1} (hl): {hl.text[:55]}")

    # ── Cores de Highlight ──────────────────────────────────────────

    def set_highlight_color(self, color: str) -> None:
        key = color.strip().lower()
        if key not in HIGHLIGHT_COLORS and not (key.startswith("#") and len(key) in (4, 7)):
            self.notify(f"Cor inválida: {color}. Use {', '.join(HIGHLIGHT_COLOR_ORDER)}.", is_error=True)
            return
        self.settings.highlight_color = key
        self.settings.save()
        self._update_statusbar()
        self.notify(f"Cor de highlight: {HIGHLIGHT_COLOR_LABELS.get(key, key)}")

    def cycle_highlight_color(self) -> None:
        cur = self.settings.highlight_color.lower()
        if cur in HIGHLIGHT_COLOR_ORDER:
            nxt = HIGHLIGHT_COLOR_ORDER[(HIGHLIGHT_COLOR_ORDER.index(cur) + 1) % len(HIGHLIGHT_COLOR_ORDER)]
        else:
            nxt = HIGHLIGHT_COLOR_ORDER[0]
        self.set_highlight_color(nxt)

    # ── Hints de Links (f / F) ──────────────────────────────────────

    def _start_hints(self, display_only: bool = False) -> None:
        count = self.canvas.start_hints()
        if count == 0:
            self.canvas.stop_hints()
            self.notify("Nenhum link visível nesta página.")
            return
        self._hint_display_only = display_only
        self.set_mode("HINT")
        self.notify(f"Hints ({'exibir' if display_only else 'seguir'}): digite o rótulo • Esc cancelar")

    def _handle_hint_key(self, event: QKeyEvent) -> None:
        key = event.key()
        txt = event.text().lower()
        if key == Qt.Key.Key_Backspace:
            self.canvas.hints_prefix = self.canvas.hints_prefix[:-1]
            self.canvas.viewport().update()
            return
        if not txt or not txt.isalpha():
            return
        self.canvas.hints_prefix += txt
        matches = [h for h in self.canvas.hints if h.label.startswith(self.canvas.hints_prefix)]
        if not matches:
            self._reset_to_normal()
            self.notify("Hint não encontrado.")
            return
        if len(matches) == 1 and matches[0].label == self.canvas.hints_prefix:
            chosen = matches[0]
            self._reset_to_normal()
            if self._hint_display_only:
                dest = chosen.url if chosen.url else f"Página {chosen.target_page + 1}"
                QGuiApplication.clipboard().setText(dest)
                self.notify(f"Link (copiado): {dest}", timeout_ms=5000)
            else:
                self._on_link_activated(chosen.target_page, chosen.target_location, chosen.url)
        else:
            self.canvas.viewport().update()

    def _on_link_activated(self, target_page: int, location: QPointF, url: str) -> None:
        if target_page >= 0:
            self._push_jump_point()
            pt_h = max(1.0, float(self.doc.pagePointSize(target_page).height()))
            rel_y = max(0.0, min(1.0, float(location.y()) / pt_h)) if location.y() > 0 else 0.0
            self.canvas.jump_to_page(target_page, rel_y)
            self._push_jump_point()
            self.notify(f"Link → página {target_page + 1}")
        elif url:
            QDesktopServices.openUrl(QUrl(url))
            self.notify(f"Abrindo URL: {url}")

    # ── Busca (/ e ?) ───────────────────────────────────────────────

    def _open_inputbar(self, prefix: str, initial: str = "") -> None:
        self._count_buf = ""
        self._pending = ""
        self._update_pending_display()
        self.set_mode("COMMAND" if prefix == ":" else "SEARCH")
        self.inputbar.activate(prefix, initial)

    def _on_input_cancelled(self) -> None:
        self.set_mode("NORMAL")
        self.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _on_input_submitted(self, prefix: str, text: str) -> None:
        self.set_mode("NORMAL")
        self.setFocus(Qt.FocusReason.ShortcutFocusReason)
        if prefix == ":":
            self.execute_command(text)
        elif prefix == "/":
            self.start_search(text, direction=1)
        elif prefix == "?":
            self.start_search(text, direction=-1)

    def start_search(self, query: str, direction: int = 1) -> None:
        q = query.strip()
        if not q:
            return
        self._search_query = q
        self._search_direction = direction
        self._search_origin_page = self.canvas.current_page
        self._search_pending_jump = True
        self.canvas.search_results = []
        self.canvas.search_active_index = -1
        self.search_model.setSearchString("")
        self.search_model.setSearchString(q)
        self._collect_search_results()
        if self.canvas.search_results:
            self._jump_initial_search_match()

    def _on_search_status(self, status) -> None:
        if status == QPdfSearchModel.Status.Finished:
            self._collect_search_results()
            if self._search_pending_jump:
                self._jump_initial_search_match()

    def _collect_search_results(self) -> None:
        results: list[tuple[int, list[QRectF]]] = []
        rows = self.search_model.rowCount(QModelIndex())
        role_page = int(QPdfSearchModel.Role.Page.value)
        role_loc = int(QPdfSearchModel.Role.Location.value)
        for i in range(rows):
            idx = self.search_model.index(i, 0)
            page = int(self.search_model.data(idx, role_page))
            loc = self.search_model.data(idx, role_loc)
            # Obtém bounding boxes exatas da ocorrência via QPdfLink.rectangles()
            rects: list[QRectF] = []
            try:
                res = self.search_model.resultAtIndex(i)
                if hasattr(res, "rectangles"):
                    raw_lists = [
                        [float(r.x()), float(r.y()), float(r.width()), float(r.height())]
                        for r in (res.rectangles() or [])
                        if r.width() > 0.05 or r.height() > 0.05
                    ]
                    for m in _merge_line_rects(raw_lists):
                        rects.append(QRectF(m[0], m[1], m[2], m[3]))
            except Exception:
                pass
            if not rects and isinstance(loc, QPointF):
                rects.append(QRectF(loc.x() - 12, loc.y() - 8, 28, 14))
            results.append((page, rects))
        self.canvas.search_results = results
        self.canvas.viewport().update()

    def _jump_initial_search_match(self) -> None:
        self._search_pending_jump = False
        results = self.canvas.search_results
        if not results:
            self.notify(f"Não encontrado: {self._search_query}", is_error=True)
            return
        cur_p = self._search_origin_page
        if self._search_direction > 0:
            idx = next((i for i, (p, _) in enumerate(results) if p >= cur_p), 0)
        else:
            idx = next((i for i in range(len(results) - 1, -1, -1) if results[i][0] <= cur_p), len(results) - 1)
        self._focus_search_index(idx)

    def _step_search(self, step: int) -> None:
        if not self._search_query:
            self.notify("Nenhuma busca anterior.")
            return
        results = self.canvas.search_results
        if not results:
            self._collect_search_results()
            results = self.canvas.search_results
        if not results:
            self.notify(f"Não encontrado: {self._search_query}", is_error=True)
            return
        cur = self.canvas.search_active_index
        if cur < 0:
            idx = 0 if step >= 0 else len(results) - 1
        else:
            idx = (cur + step) % len(results)
        self._focus_search_index(idx)

    def _focus_search_index(self, idx: int) -> None:
        results = self.canvas.search_results
        if not results:
            return
        self.canvas.search_active_index = idx
        page, rects = results[idx]
        self._push_jump_point()
        if rects:
            pt_h = max(1.0, float(self.doc.pagePointSize(page).height()))
            self.canvas.jump_to_page(page, max(0.0, (rects[0].top() - 80.0) / pt_h))
            self.canvas.ensure_pdf_rect_visible(page, rects[0])
        else:
            self.canvas.jump_to_page(page, 0.0)
        self.canvas.viewport().update()
        self.notify(f"/{self._search_query}  [{idx + 1}/{len(results)}]")

    def highlight_search_matches_on_page(self) -> None:
        if not self.canvas.search_results:
            self.notify("Faça uma busca (/texto) antes de destacar.", is_error=True)
            return
        page = self.canvas.current_page
        matches = [r for p, rects in self.canvas.search_results if p == page for r in rects]
        if not matches:
            self.notify(f"Nenhuma ocorrência de '{self._search_query}' na página {page + 1}.")
            return
        self.undo_stack.push("highlight busca", self.state)
        for p, rects in self.canvas.search_results:
            if p != page or not rects:
                continue
            rect_list = [[float(r.x()), float(r.y()), float(r.width()), float(r.height())] for r in rects]
            self.state.highlights.append(
                Highlight(
                    page=page,
                    start_index=-1,
                    end_index=-1,
                    text=self._search_query,
                    rects=rect_list,
                    color=self.settings.highlight_color,
                )
            )
        self._persist_if_auto()
        self._refresh_annotations_views()
        self.notify(f"Ocorrências de '{self._search_query}' destacadas na página {page + 1}.")

    # ── Painéis Laterais & Overlays ─────────────────────────────────

    def toggle_toc(self) -> None:
        if self.toc_panel.isVisible():
            self._close_side_panels()
        else:
            self.annots_panel.hide()
            self.toc_panel.show()
            self.set_mode("INDEX")
            self.toc_panel.focus_panel()

    def toggle_annots_panel(self) -> None:
        if self.annots_panel.isVisible():
            self._close_side_panels()
        else:
            self.toc_panel.hide()
            self.annots_panel.refresh(self.state, select_id=self.canvas.focused_annot_id)
            self.annots_panel.show()
            self.set_mode("ANNOTS")
            self.annots_panel.focus_panel()

    def _close_side_panels(self) -> None:
        self.toc_panel.hide()
        self.annots_panel.hide()
        self.set_mode("NORMAL")
        self.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _on_toc_jump(self, page: int) -> None:
        self._push_jump_point()
        self.canvas.jump_to_page(page, 0.0)
        self._push_jump_point()
        self.notify(f"Sumário → página {page + 1}")

    def _on_annot_jump(self, kind: str, aid: str) -> None:
        self.canvas.focused_annot_id = aid
        self._push_jump_point()
        if kind == "page_comment":
            pc = self.state.find_page_comment(aid)
            if pc:
                self.canvas.jump_to_page(pc.page, 0.0)
        else:
            hl = self.state.find_highlight(aid)
            if hl:
                pt_h = max(1.0, float(self.doc.pagePointSize(hl.page).height()))
                _, by, _, _ = hl.bounding_rect()
                self.canvas.jump_to_page(hl.page, max(0.0, (by - 60.0) / pt_h))
                self.canvas.ensure_pdf_rect_visible(hl.page, hl.bounding_rect())
        self.canvas.viewport().update()

    def _on_annot_edit(self, kind: str, aid: str) -> None:
        if kind == "page_comment":
            pc = self.state.find_page_comment(aid)
            if pc:
                self._open_edit_page_comment(pc)
        else:
            hl = self.state.find_highlight(aid)
            if hl:
                self._open_edit_highlight(hl)

    def _on_annot_delete(self, kind: str, aid: str) -> None:
        if kind == "page_comment":
            self.undo_stack.push("remover comentário de página", self.state)
            self.state.page_comments = [c for c in self.state.page_comments if c.id != aid]
        else:
            self.undo_stack.push("remover highlight", self.state)
            self.state.highlights = [h for h in self.state.highlights if h.id != aid]
        self._persist_if_auto()
        self._refresh_annotations_views()
        self.notify("Anotação removida (u para desfazer).")

    def _on_annot_cycle_color(self, kind: str, aid: str) -> None:
        obj = self.state.find_page_comment(aid) if kind == "page_comment" else self.state.find_highlight(aid)
        if obj is None:
            return
        cur = obj.color.lower()
        nxt = HIGHLIGHT_COLOR_ORDER[(HIGHLIGHT_COLOR_ORDER.index(cur) + 1) % len(HIGHLIGHT_COLOR_ORDER)] if cur in HIGHLIGHT_COLOR_ORDER else HIGHLIGHT_COLOR_ORDER[0]
        self.undo_stack.push("trocar cor", self.state)
        obj.color = nxt
        self._persist_if_auto()
        self._refresh_annotations_views(select_id=aid)

    def _on_annotation_clicked(self, kind: str, aid: str) -> None:
        self._on_annot_edit(kind, aid)

    def show_help(self) -> None:
        lines: list[str] = []
        for section, items in HELP_SECTIONS:
            lines.append(f"══ {section} ══")
            for k, desc in items:
                lines.append(f"  {k:<28}  {desc}")
            lines.append("")
        self._position_overlays()
        self.set_mode("HELP")
        self.help_overlay.show_content("ZathVim — Guia de Atalhos (Zathura + Vim)", "\n".join(lines))

    def show_info(self) -> None:
        if self.current_file is None:
            self.notify("Nenhum PDF aberto.", is_error=True)
            return
        meta = self.doc.metaData
        hl_only = sum(1 for h in self.state.highlights if not h.is_commented)
        sel_c = sum(1 for h in self.state.highlights if h.is_commented)
        page_c = len(self.state.page_comments)
        info = [
            f"Arquivo:        {self.current_file}",
            f"Páginas:        {self.doc.pageCount()}",
            f"Título:         {meta(QPdfDocument.MetaDataField.Title) or '—'}",
            f"Autor:          {meta(QPdfDocument.MetaDataField.Author) or '—'}",
            f"Assunto:        {meta(QPdfDocument.MetaDataField.Subject) or '—'}",
            f"Criador:        {meta(QPdfDocument.MetaDataField.Creator) or '—'}",
            f"Produtor:       {meta(QPdfDocument.MetaDataField.Producer) or '—'}",
            f"SHA-256:        {self.state.pdf_sha256[:24]}...",
            "",
            "══ Anotações neste documento ══",
            f"  Highlights simples:          {hl_only}",
            f"  Comentários por seleção:     {sel_c}",
            f"  Comentários por página:      {page_c}",
            f"  Marcas Vim (m<char>):        {len(self.state.marks)}",
            f"  Bookmarks (:bmark):          {len(self.state.bookmarks)}",
        ]
        self._position_overlays()
        self.set_mode("HELP")
        self.help_overlay.show_content("Informações do Documento", "\n".join(info))

    def _on_help_closed(self) -> None:
        self.help_overlay.hide()
        self._restore_focus_after_overlay()

    # ── Zoom / View Toggles / Print ─────────────────────────────────

    def zoom_step(self, steps: int = 1) -> None:
        factor = (1.0 + self.settings.zoom_step) ** abs(steps)
        target = self.canvas.zoom * factor if steps > 0 else self.canvas.zoom / factor
        self.canvas.set_zoom(target)

    def _move_page(self, delta: int) -> None:
        if self.doc.pageCount() == 0:
            return
        self._push_jump_point()
        target = max(0, min(self.doc.pageCount() - 1, self.canvas.current_page + delta))
        self.canvas.jump_to_page(target, 0.0)

    def toggle_recolor(self) -> None:
        self.settings.recolor = not self.settings.recolor
        self.settings.save()
        self.canvas.clear_render_cache()
        self.canvas.viewport().update()
        self._update_statusbar()
        self.notify(f"Modo escuro (recolor): {'ativo' if self.settings.recolor else 'desativado'}")

    def toggle_dual_page(self) -> None:
        self.settings.dual_page = not self.settings.dual_page
        self.settings.save()
        page = self.canvas.current_page
        if self.canvas.adjust_mode in ("width", "best-fit"):
            self.canvas.zoom = self.canvas.compute_fit_zoom(self.canvas.adjust_mode, page)
        self.canvas.rebuild_layout()
        self.canvas.jump_to_page(page, 0.0)
        self._update_statusbar()
        self.notify(f"Página dupla: {'ativa' if self.settings.dual_page else 'desativada'}")

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def toggle_presentation(self) -> None:
        if not self._presentation_mode:
            self._presentation_mode = True
            self._pre_present_state = {
                "adjust": self.canvas.adjust_mode,
                "fullscreen": self.isFullScreen(),
            }
            self.toc_panel.hide()
            self.annots_panel.hide()
            self.statusbar.hide()
            self.showFullScreen()
            self.canvas.set_adjust_mode("best-fit")
        else:
            self._presentation_mode = False
            self.statusbar.setVisible(self.settings.show_statusbar)
            if not self._pre_present_state.get("fullscreen"):
                self.showNormal()
            self.canvas.set_adjust_mode(self._pre_present_state.get("adjust", "width"))

    def print_document(self) -> None:
        if self.doc.pageCount() == 0:
            self.notify("Nenhum PDF aberto.", is_error=True)
            return
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dlg = QPrintDialog(printer, self)
        if dlg.exec() != QPrintDialog.DialogCode.Accepted:
            return
        painter = QPainter(printer)
        n = self.doc.pageCount()
        page_rect = printer.pageRect(QPrinter.Unit.DevicePixel)
        opts = QPdfDocumentRenderOptions()
        for i in range(n):
            if i > 0:
                printer.newPage()
            sz = self.doc.pagePointSize(i)
            scale = min(page_rect.width() / max(1.0, sz.width()), page_rect.height() / max(1.0, sz.height()))
            tw, th = int(sz.width() * scale), int(sz.height() * scale)
            img = self.doc.render(i, QSize(max(1, tw), max(1, th)), opts)
            painter.drawImage(int(page_rect.left()), int(page_rect.top()), img)
        painter.end()
        self.notify(f"Enviado para impressão ({n} páginas).")

    # ── Exportação / Importação ─────────────────────────────────────

    def _export_pdf_default(self, out_arg: str = "") -> None:
        if self.current_file is None:
            self.notify("Nenhum PDF aberto.", is_error=True)
            return
        out_path = (
            Path(out_arg).expanduser()
            if out_arg
            else self.current_file.with_name(f"{self.current_file.stem}_anotado.pdf")
        )
        try:
            dst, hl_n, pc_n = export_annotated_pdf(self.state, out_path)
            self.notify(f"PDF exportado: {dst.name} ({hl_n} hl, {pc_n} p.cmt)", timeout_ms=5000)
        except Exception as exc:
            self.notify(f"Erro ao exportar PDF: {exc}", is_error=True, timeout_ms=6000)

    def _export_md_default(self, out_arg: str = "") -> None:
        if self.current_file is None:
            self.notify("Nenhum PDF aberto.", is_error=True)
            return
        out_path = (
            Path(out_arg).expanduser()
            if out_arg
            else self.current_file.with_name(f"{self.current_file.stem}_notas.md")
        )
        try:
            title = str(self.doc.metaData(QPdfDocument.MetaDataField.Title) or "")
            dst = export_markdown(self.state, out_path, doc_title=title)
            self.notify(f"Markdown exportado: {dst.name}", timeout_ms=4500)
        except Exception as exc:
            self.notify(f"Erro ao exportar Markdown: {exc}", is_error=True)

    # ── Executor de Comandos ':' ────────────────────────────────────

    def execute_command(self, raw: str) -> None:
        line = raw.strip()
        if not line:
            return
        if line.isdigit():
            self._push_jump_point()
            self.canvas.jump_to_page(int(line) - 1, 0.0)
            return

        try:
            tokens = shlex.split(line)
        except ValueError:
            tokens = line.split()
        cmd = tokens[0].lower()
        rest = line[len(tokens[0]) :].strip()
        args = tokens[1:]

        if cmd in ("q", "quit"):
            self.close()
        elif cmd == "wq":
            self.save_now()
            self.close()
        elif cmd in ("w", "write"):
            self.save_now()
        elif cmd in ("o", "open"):
            if not rest:
                self.notify("Uso: :open <caminho.pdf>", is_error=True)
            else:
                self.open_pdf(rest)
        elif cmd == "reload":
            self.reload_pdf()
        elif cmd == "page" and args:
            try:
                self._push_jump_point()
                self.canvas.jump_to_page(int(args[0]) - 1, 0.0)
            except ValueError:
                self.notify("Número de página inválido.", is_error=True)
        elif cmd in ("export-pdf", "write-pdf"):
            self._export_pdf_default(rest)
        elif cmd == "export-md":
            self._export_md_default(rest)
        elif cmd == "export-json":
            if self.current_file is None:
                self.notify("Nenhum PDF aberto.", is_error=True)
                return
            out = Path(rest).expanduser() if rest else self.current_file.with_suffix(".zathvim.json")
            saved = save_document_state(self.state, target_path=out)
            self.notify(f"JSON exportado: {saved.name}")
        elif cmd == "import-json":
            if not rest:
                self.notify("Uso: :import-json <arquivo.json>", is_error=True)
                return
            try:
                self.undo_stack.push("importar json", self.state)
                ah, ap = import_state_json(rest, self.state)
                self._persist_if_auto()
                self._refresh_annotations_views()
                self.notify(f"Importado: {ah} highlight(s), {ap} comentário(s) de página.")
            except Exception as exc:
                self.notify(f"Erro ao importar JSON: {exc}", is_error=True)
        elif cmd == "import-pdf-annots":
            if self.current_file is None:
                self.notify("Nenhum PDF aberto.", is_error=True)
                return
            try:
                self.undo_stack.push("importar anotações PDF", self.state)
                ah, ap = import_pdf_annotations(self.state)
                self._persist_if_auto()
                self._refresh_annotations_views()
                self.notify(f"Importado do PDF: {ah} hl, {ap} nota(s) de página.")
            except Exception as exc:
                self.notify(f"Erro ao importar do PDF: {exc}", is_error=True)
        elif cmd == "comment":
            self.open_page_comment_editor(create_new=False)
        elif cmd == "comment-new":
            self.open_page_comment_editor(create_new=True)
        elif cmd == "delete-page-comment":
            self.delete_page_comments_current()
        elif cmd in ("comments", "annots"):
            self.toggle_annots_panel()
        elif cmd in ("toc", "index"):
            self.toggle_toc()
        elif cmd in ("hl", "color"):
            if args:
                self.set_highlight_color(args[0])
            else:
                self.notify(f"Cor ativa: {self.settings.highlight_color} (opções: {', '.join(HIGHLIGHT_COLOR_ORDER)})")
        elif cmd == "hl-search":
            self.highlight_search_matches_on_page()
        elif cmd in ("nohl", "noh"):
            self.canvas.search_results = []
            self.canvas.search_active_index = -1
            self.canvas.viewport().update()
            self.notify("Destaques de busca limpos.")
        elif cmd == "bmark":
            if not args:
                self.notify("Uso: :bmark <nome>", is_error=True)
                return
            name = rest
            self.state.bookmarks[name] = Bookmark(
                name=name, page=self.canvas.current_page, rel_y=self.canvas.current_rel_y()
            )
            self._persist_if_auto()
            self.notify(f"Bookmark '{name}' salvo na p.{self.canvas.current_page + 1}.")
        elif cmd == "bdelete":
            if rest in self.state.bookmarks:
                del self.state.bookmarks[rest]
                self._persist_if_auto()
                self.notify(f"Bookmark '{rest}' removido.")
            else:
                self.notify(f"Bookmark '{rest}' não encontrado.", is_error=True)
        elif cmd == "blist":
            lines = [
                f"  {b.name:<28} p.{b.page + 1}"
                for b in sorted(self.state.bookmarks.values(), key=lambda x: (x.page, x.name))
            ] or ["  (Nenhum bookmark salvo)"]
            self._position_overlays()
            self.set_mode("HELP")
            self.help_overlay.show_content("Bookmarks", "\n".join(lines))
        elif cmd == "marks":
            lines = [
                f"  '{k}   p.{m.page + 1}  (y={int(m.rel_y * 100)}%)"
                for k, m in sorted(self.state.marks.items())
            ] or ["  (Nenhuma marca definida — use m<char>)"]
            self._position_overlays()
            self.set_mode("HELP")
            self.help_overlay.show_content("Marcas Vim (m<char>)", "\n".join(lines))
        elif cmd == "set":
            if not args:
                self.notify("Uso: :set <opção> [valor]", is_error=True)
                return
            opt = args[0]
            val = args[1] if len(args) > 1 else None
            ok, msg = self.settings.set_option(opt, val)
            if ok:
                self.settings.save()
                self.canvas.clear_render_cache()
                self.canvas.rebuild_layout()
                self._sync_ui_settings()
                self.canvas.viewport().update()
                self._update_statusbar()
            self.notify(msg, is_error=not ok)
        elif cmd == "map":
            if len(args) < 2:
                self.notify("Uso: :map <tecla> <comando>", is_error=True)
                return
            self.settings.custom_maps[args[0]] = " ".join(args[1:])
            self.settings.save()
            self.notify(f"Mapeado: {args[0]} → {' '.join(args[1:])}")
        elif cmd == "unmap":
            if not args:
                self.notify("Uso: :unmap <tecla>", is_error=True)
                return
            self.settings.custom_maps.pop(args[0], None)
            self.settings.save()
            self.notify(f"Atalho removido: {args[0]}")
        elif cmd == "rotate":
            arg = (args[0] if args else "cw").lower()
            if arg == "cw":
                self.canvas.set_rotation(self.canvas.rotation + 90)
            elif arg == "ccw":
                self.canvas.set_rotation(self.canvas.rotation - 90)
            elif arg in ("0", "90", "180", "270"):
                self.canvas.set_rotation(int(arg))
            self._update_statusbar()
        elif cmd == "undo":
            lbl = self.undo_stack.undo(self.state)
            self._persist_if_auto()
            self._refresh_annotations_views()
            self.notify(f"Desfeito: {lbl}" if lbl else "Nada para desfazer.")
        elif cmd == "redo":
            lbl = self.undo_stack.redo(self.state)
            self._persist_if_auto()
            self._refresh_annotations_views()
            self.notify(f"Refeito: {lbl}" if lbl else "Nada para refazer.")
        elif cmd == "print":
            self.print_document()
        elif cmd == "info":
            self.show_info()
        elif cmd in ("keys", "help"):
            self.show_help()
        else:
            self.notify(f"Comando desconhecido: :{cmd} (use :help)", is_error=True)

    # ── Fechamento ──────────────────────────────────────────────────

    def closeEvent(self, event) -> None:
        if self.current_file is not None:
            self._persist_if_auto()
        self.settings.save()
        super().closeEvent(event)
