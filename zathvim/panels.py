"""Painéis e overlays 100% orientados ao teclado (estilo Vim).

Contém:
- TocPanel: Sumário / Índice do PDF (Tab)
- AnnotationsPanel: Highlights, Comentários por Seleção e Comentários por Página (ca / cl / ,a)
- CommentEditorOverlay: Editor modal flutuante com mini-modos Insert/Normal (cp / cP / cs / ce)
- HelpOverlay: Guia pesquisável de atalhos (F1 / g? / :keys) e Info (:info)
"""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent
from PySide6.QtPdf import QPdfBookmarkModel
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .config import HIGHLIGHT_COLOR_LABELS, HIGHLIGHT_COLOR_ORDER, resolve_color
from .models import DocumentState, Highlight, PageComment


class _VimTreeWidget(QTreeWidget):
    keyIntercepted = Signal(QKeyEvent)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        self.keyIntercepted.emit(event)


class _VimListWidget(QListWidget):
    keyIntercepted = Signal(QKeyEvent)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        self.keyIntercepted.emit(event)


# ────────────────────────────────────────────────────────────────────
# Painel de Sumário / Índice (Tab)
# ────────────────────────────────────────────────────────────────────


class TocPanel(QWidget):
    jumpRequested = Signal(int)  # page (0-indexed)
    closed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("SidePanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumWidth(260)
        self.setMaximumWidth(440)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QLabel("SUMÁRIO / ÍNDICE")
        header.setObjectName("PanelHeader")
        layout.addWidget(header)

        self.filter_edit = QLineEdit()
        self.filter_edit.setObjectName("PanelFilter")
        self.filter_edit.setPlaceholderText("/ filtrar capítulos...")
        self.filter_edit.textChanged.connect(self._apply_filter)
        self.filter_edit.hide()
        layout.addWidget(self.filter_edit)

        self.tree = _VimTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(16)
        self.tree.keyIntercepted.connect(self._on_tree_key)
        self.tree.itemDoubleClicked.connect(self._activate_current)
        layout.addWidget(self.tree, stretch=1)

        hint = QLabel("j/k mover • h/l recolher/expandir • Enter ir • / filtrar • Esc sair")
        hint.setObjectName("PanelHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.filter_edit.installEventFilter(self)

    def load_bookmarks(self, model: QPdfBookmarkModel) -> None:
        self.tree.clear()

        def walk(parent_index, parent_item):
            rows = model.rowCount(parent_index)
            for row in range(rows):
                idx = model.index(row, 0, parent_index)
                title = str(model.data(idx, int(QPdfBookmarkModel.Role.Title.value)) or "Sem título")
                page = model.data(idx, int(QPdfBookmarkModel.Role.Page.value))
                page_int = int(page) if isinstance(page, int) and page >= 0 else 0
                item = QTreeWidgetItem([f"{title}   · p.{page_int + 1}"])
                item.setData(0, Qt.ItemDataRole.UserRole, page_int)
                item.setData(0, Qt.ItemDataRole.UserRole + 1, title.lower())
                if parent_item is None:
                    self.tree.addTopLevelItem(item)
                else:
                    parent_item.addChild(item)
                walk(idx, item)

        walk(QModelIndex(), None)
        self.tree.expandToDepth(1)
        if self.tree.topLevelItemCount() == 0:
            empty = QTreeWidgetItem(["(Este PDF não possui sumário)"])
            empty.setData(0, Qt.ItemDataRole.UserRole, -1)
            self.tree.addTopLevelItem(empty)
        else:
            self.tree.setCurrentItem(self.tree.topLevelItem(0))

    def focus_panel(self) -> None:
        self.tree.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _activate_current(self) -> None:
        item = self.tree.currentItem()
        if item is None:
            return
        page = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(page, int) and page >= 0:
            self.jumpRequested.emit(page)

    def _apply_filter(self, query: str) -> None:
        q = query.strip().lower()

        def filter_item(item: QTreeWidgetItem) -> bool:
            title = str(item.data(0, Qt.ItemDataRole.UserRole + 1) or "")
            child_match = False
            for i in range(item.childCount()):
                if filter_item(item.child(i)):
                    child_match = True
            matched = (not q) or (q in title) or child_match
            item.setHidden(not matched)
            if q and child_match:
                item.setExpanded(True)
            return matched

        for i in range(self.tree.topLevelItemCount()):
            filter_item(self.tree.topLevelItem(i))

    def eventFilter(self, obj, event) -> bool:
        if obj is self.filter_edit and event.type() == event.Type.KeyPress:
            k = event.key()
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape):
                if k == Qt.Key.Key_Escape:
                    self.filter_edit.clear()
                    self.filter_edit.hide()
                self.tree.setFocus()
                return True
        return super().eventFilter(obj, event)

    def _on_tree_key(self, event: QKeyEvent) -> None:
        key = event.key()
        txt = event.text()
        cur = self.tree.currentItem()

        if key in (Qt.Key.Key_Escape, Qt.Key.Key_Tab) or txt == "q":
            self.closed.emit()
        elif txt == "j" or key == Qt.Key.Key_Down:
            nxt = self.tree.itemBelow(cur) if cur else self.tree.topLevelItem(0)
            if nxt:
                self.tree.setCurrentItem(nxt)
        elif txt == "k" or key == Qt.Key.Key_Up:
            prv = self.tree.itemAbove(cur) if cur else self.tree.topLevelItem(0)
            if prv:
                self.tree.setCurrentItem(prv)
        elif txt == "l" or key == Qt.Key.Key_Right:
            if cur and cur.childCount() > 0:
                cur.setExpanded(True)
        elif txt == "h" or key == Qt.Key.Key_Left:
            if cur:
                if cur.isExpanded():
                    cur.setExpanded(False)
                elif cur.parent():
                    self.tree.setCurrentItem(cur.parent())
        elif txt == "g":
            first = self.tree.topLevelItem(0)
            if first:
                self.tree.setCurrentItem(first)
        elif txt == "G":
            item = self.tree.topLevelItem(self.tree.topLevelItemCount() - 1)
            while item and item.isExpanded() and item.childCount() > 0:
                item = item.child(item.childCount() - 1)
            if item:
                self.tree.setCurrentItem(item)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._activate_current()
        elif txt == "/":
            self.filter_edit.show()
            self.filter_edit.setFocus()


# ────────────────────────────────────────────────────────────────────
# Painel de Anotações & Comentários (ca / cl / ,a)
# ────────────────────────────────────────────────────────────────────


FILTER_MODES = [
    ("all", "Todos"),
    ("highlight", "Highlights"),
    ("selection_comment", "Coment. Seleção"),
    ("page_comment", "Coment. Página"),
]


class AnnotationsPanel(QWidget):
    jumpRequested = Signal(str, str)    # kind, id
    editRequested = Signal(str, str)    # kind, id
    deleteRequested = Signal(str, str)  # kind, id
    colorCycleRequested = Signal(str, str)  # kind, id
    closed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("SidePanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumWidth(290)
        self.setMaximumWidth(480)

        self._state: DocumentState | None = None
        self._filter_idx: int = 0
        self._search_text: str = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.header = QLabel("ANOTAÇÕES  [Todos]")
        self.header.setObjectName("PanelHeader")
        layout.addWidget(self.header)

        self.filter_edit = QLineEdit()
        self.filter_edit.setObjectName("PanelFilter")
        self.filter_edit.setPlaceholderText("/ filtrar anotações...")
        self.filter_edit.textChanged.connect(self._on_filter_changed)
        self.filter_edit.hide()
        layout.addWidget(self.filter_edit)

        self.list_widget = _VimListWidget()
        self.list_widget.setWordWrap(True)
        self.list_widget.keyIntercepted.connect(self._on_list_key)
        self.list_widget.itemDoubleClicked.connect(self._activate_current)
        layout.addWidget(self.list_widget, stretch=1)

        hint = QLabel("j/k mover • Enter ir • e editar • c cor • d apagar • t tipo • / filtro • Esc sair")
        hint.setObjectName("PanelHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.filter_edit.installEventFilter(self)

    def refresh(self, state: DocumentState | None, select_id: str | None = None) -> None:
        self._state = state
        mode_key, mode_label = FILTER_MODES[self._filter_idx]
        self.header.setText(f"ANOTAÇÕES  [{mode_label}]")

        if select_id is None and self.list_widget.currentItem() is not None:
            data = self.list_widget.currentItem().data(Qt.ItemDataRole.UserRole)
            if isinstance(data, tuple):
                select_id = data[1]

        self.list_widget.clear()
        if state is None:
            return

        q = self._search_text.strip().lower()
        target_row = 0
        row_idx = 0

        for kind, obj in state.all_annotations_sorted():
            if mode_key != "all" and kind != mode_key:
                continue

            if isinstance(obj, PageComment):
                snippet = " ".join(obj.text.split())
                searchable = f"pagina página {obj.page + 1} {obj.text}".lower()
                display = f"[P{obj.page + 1}] 📄 Página\n{snippet}"
                color_hex = resolve_color(obj.color)
            else:
                quoted = " ".join(obj.text.split())
                if len(quoted) > 90:
                    quoted = quoted[:87] + "..."
                if obj.is_commented:
                    cmt = " ".join(obj.comment.split())
                    display = f"[P{obj.page + 1}] 💬 \"{quoted}\"\n   ↳ {cmt}"
                    searchable = f"selecao seleção {obj.page + 1} {obj.text} {obj.comment}".lower()
                else:
                    display = f"[P{obj.page + 1}] 🖍 \"{quoted}\""
                    searchable = f"highlight {obj.page + 1} {obj.text}".lower()
                color_hex = resolve_color(obj.color)

            if q and q not in searchable:
                continue

            item = QListWidgetItem(display)
            item.setData(Qt.ItemDataRole.UserRole, (kind, obj.id))
            item.setForeground(QColor("#ECEFF4"))
            # Barra lateral discreta via background tintado sutilmente
            c = QColor(color_hex)
            c.setAlpha(28)
            item.setBackground(c)
            self.list_widget.addItem(item)
            if select_id and obj.id == select_id:
                target_row = row_idx
            row_idx += 1

        if self.list_widget.count() == 0:
            empty = QListWidgetItem("(Nenhuma anotação neste filtro)")
            empty.setData(Qt.ItemDataRole.UserRole, None)
            self.list_widget.addItem(empty)
        else:
            self.list_widget.setCurrentRow(target_row)

    def focus_panel(self) -> None:
        self.list_widget.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _current_payload(self) -> tuple[str, str] | None:
        item = self.list_widget.currentItem()
        if item is None:
            return None
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, tuple) and len(data) == 2:
            return data
        return None

    def _activate_current(self) -> None:
        p = self._current_payload()
        if p:
            self.jumpRequested.emit(p[0], p[1])

    def _on_filter_changed(self, text: str) -> None:
        self._search_text = text
        self.refresh(self._state)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.filter_edit and event.type() == event.Type.KeyPress:
            k = event.key()
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape):
                if k == Qt.Key.Key_Escape:
                    self.filter_edit.clear()
                    self.filter_edit.hide()
                self.list_widget.setFocus()
                return True
        return super().eventFilter(obj, event)

    def _on_list_key(self, event: QKeyEvent) -> None:
        key = event.key()
        txt = event.text()
        row = self.list_widget.currentRow()
        count = self.list_widget.count()

        if key == Qt.Key.Key_Escape or txt == "q":
            self.closed.emit()
        elif txt == "j" or key == Qt.Key.Key_Down:
            if count > 0:
                self.list_widget.setCurrentRow(min(count - 1, row + 1))
        elif txt == "k" or key == Qt.Key.Key_Up:
            if count > 0:
                self.list_widget.setCurrentRow(max(0, row - 1))
        elif txt == "g":
            if count > 0:
                self.list_widget.setCurrentRow(0)
        elif txt == "G":
            if count > 0:
                self.list_widget.setCurrentRow(count - 1)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._activate_current()
        elif txt == "e":
            p = self._current_payload()
            if p:
                self.editRequested.emit(p[0], p[1])
        elif txt == "d":
            p = self._current_payload()
            if p:
                self.deleteRequested.emit(p[0], p[1])
        elif txt == "c":
            p = self._current_payload()
            if p:
                self.colorCycleRequested.emit(p[0], p[1])
        elif txt == "t":
            self._filter_idx = (self._filter_idx + 1) % len(FILTER_MODES)
            self.refresh(self._state)
        elif txt == "/":
            self.filter_edit.show()
            self.filter_edit.setFocus()


# ────────────────────────────────────────────────────────────────────
# Editor Modal Flutuante de Comentário (estilo Vim Insert/Normal)
# ────────────────────────────────────────────────────────────────────


class _VimCommentEdit(QPlainTextEdit):
    """Editor de texto com Ctrl+S/Ctrl+Enter para salvar e mini-modo Normal via Esc."""

    saveRequested = Signal()
    cancelRequested = Signal()
    colorRequested = Signal(str)
    modeChanged = Signal(str)  # "INSERT" | "NORMAL"

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.vim_mode: str = "INSERT"
        self._pending: str = ""
        self._cmd_buf: str = ""

    def reset_mode(self) -> None:
        self.vim_mode = "INSERT"
        self._pending = ""
        self._cmd_buf = ""
        self.setOverwriteMode(False)
        self.modeChanged.emit("INSERT")

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        txt = event.text()

        # Atalhos globais de salvar e cor
        if (mods & Qt.KeyboardModifier.ControlModifier) and key in (
            Qt.Key.Key_S,
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            self.saveRequested.emit()
            return

        if (mods & Qt.KeyboardModifier.AltModifier) and txt in "123456":
            idx = int(txt) - 1
            if 0 <= idx < len(HIGHLIGHT_COLOR_ORDER):
                self.colorRequested.emit(HIGHLIGHT_COLOR_ORDER[idx])
            return

        if self.vim_mode == "INSERT":
            if key == Qt.Key.Key_Escape:
                self.vim_mode = "NORMAL"
                self._pending = ""
                self._cmd_buf = ""
                self.modeChanged.emit("NORMAL")
                return
            super().keyPressEvent(event)
            return

        # ── Mini-modo NORMAL dentro do editor ──
        if self._cmd_buf:
            if key == Qt.Key.Key_Escape:
                self._cmd_buf = ""
                self.modeChanged.emit("NORMAL")
                return
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                cmd = self._cmd_buf.strip()
                self._cmd_buf = ""
                if cmd in (":w", ":wq", ":x"):
                    self.saveRequested.emit()
                elif cmd in (":q", ":q!"):
                    self.cancelRequested.emit()
                else:
                    self.modeChanged.emit("NORMAL")
                return
            if key == Qt.Key.Key_Backspace:
                self._cmd_buf = self._cmd_buf[:-1]
                self.modeChanged.emit(self._cmd_buf or "NORMAL")
                return
            if txt:
                self._cmd_buf += txt
                self.modeChanged.emit(self._cmd_buf)
            return

        if self._pending == "Z":
            self._pending = ""
            if txt == "Z":
                self.saveRequested.emit()
            elif txt == "Q":
                self.cancelRequested.emit()
            return

        if txt == "Z":
            self._pending = "Z"
            return
        if txt == ":":
            self._cmd_buf = ":"
            self.modeChanged.emit(":")
            return
        if key == Qt.Key.Key_Escape:
            self.cancelRequested.emit()
            return
        if txt == "i":
            self.vim_mode = "INSERT"
            self.modeChanged.emit("INSERT")
            return
        if txt == "a":
            cur = self.textCursor()
            cur.movePosition(cur.MoveOperation.Right)
            self.setTextCursor(cur)
            self.vim_mode = "INSERT"
            self.modeChanged.emit("INSERT")
            return
        if txt == "o":
            cur = self.textCursor()
            cur.movePosition(cur.MoveOperation.EndOfLine)
            cur.insertText("\n")
            self.setTextCursor(cur)
            self.vim_mode = "INSERT"
            self.modeChanged.emit("INSERT")
            return
        if txt == "O":
            cur = self.textCursor()
            cur.movePosition(cur.MoveOperation.StartOfLine)
            cur.insertText("\n")
            cur.movePosition(cur.MoveOperation.Up)
            self.setTextCursor(cur)
            self.vim_mode = "INSERT"
            self.modeChanged.emit("INSERT")
            return
        if txt == "h":
            self.moveCursor(self.textCursor().MoveOperation.Left)
        elif txt == "l":
            self.moveCursor(self.textCursor().MoveOperation.Right)
        elif txt == "j":
            self.moveCursor(self.textCursor().MoveOperation.Down)
        elif txt == "k":
            self.moveCursor(self.textCursor().MoveOperation.Up)
        elif txt == "w":
            self.moveCursor(self.textCursor().MoveOperation.NextWord)
        elif txt == "b":
            self.moveCursor(self.textCursor().MoveOperation.PreviousWord)
        elif txt == "0":
            self.moveCursor(self.textCursor().MoveOperation.StartOfLine)
        elif txt == "$":
            self.moveCursor(self.textCursor().MoveOperation.EndOfLine)
        elif txt == "x":
            cur = self.textCursor()
            cur.deleteChar()
        elif txt == "u":
            self.undo()


class CommentEditorOverlay(QFrame):
    """Overlay flutuante para criar/editar comentário de página ou de seleção."""

    saved = Signal(str, str)  # text, color
    cancelled = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CommentEditorFrame")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._color: str = "yellow"
        self.context: dict = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 10)
        layout.setSpacing(8)

        top = QHBoxLayout()
        self.title_label = QLabel("Comentário")
        self.title_label.setObjectName("CommentTitle")
        top.addWidget(self.title_label, stretch=1)

        self.color_badge = QLabel("")
        top.addWidget(self.color_badge)

        self.mode_label = QLabel("INSERT")
        self.mode_label.setStyleSheet(
            "background-color: #A3BE8C; color: #14171D; font-weight: bold; "
            "padding: 1px 7px; border-radius: 2px; font-size: 10px;"
        )
        top.addWidget(self.mode_label)
        layout.addLayout(top)

        self.quote_label = QLabel("")
        self.quote_label.setObjectName("CommentQuote")
        self.quote_label.setWordWrap(True)
        self.quote_label.hide()
        layout.addWidget(self.quote_label)

        self.editor = _VimCommentEdit()
        self.editor.setObjectName("CommentTextEdit")
        self.editor.setMinimumHeight(130)
        self.editor.saveRequested.connect(self._emit_save)
        self.editor.cancelRequested.connect(self.cancelled.emit)
        self.editor.colorRequested.connect(self.set_color)
        self.editor.modeChanged.connect(self._on_mode_changed)
        layout.addWidget(self.editor, stretch=1)

        footer = QLabel(
            "Ctrl+S / Ctrl+Enter: salvar  •  Esc: Normal (i editar, ZZ/:wq salvar, ZQ/:q! sair)  •  Alt+1..6: cor"
        )
        footer.setObjectName("CommentFooter")
        footer.setWordWrap(True)
        layout.addWidget(footer)

        self.hide()

    def open_editor(
        self,
        title: str,
        initial_text: str,
        color: str,
        context: dict,
        quote: str = "",
    ) -> None:
        self.context = context
        self.title_label.setText(title)
        self.set_color(color)
        if quote.strip():
            preview = " ".join(quote.split())
            if len(preview) > 220:
                preview = preview[:217] + "..."
            self.quote_label.setText(f"“{preview}”")
            self.quote_label.show()
        else:
            self.quote_label.hide()

        self.editor.setPlainText(initial_text)
        cur = self.editor.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        self.editor.setTextCursor(cur)
        self.editor.reset_mode()
        self.show()
        self.raise_()
        self.editor.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def set_color(self, color: str) -> None:
        self._color = color
        hx = resolve_color(color)
        label = HIGHLIGHT_COLOR_LABELS.get(color.lower(), color)
        self.color_badge.setText(f"● {label}")
        self.color_badge.setStyleSheet(f"color: {hx}; font-size: 11px; font-weight: bold;")
        self.quote_label.setStyleSheet(
            f"color: #D8DEE9; background-color: #171A21; border-left: 3px solid {hx}; "
            f"padding: 6px 8px; font-size: 11px; border-radius: 2px;"
        )

    def _on_mode_changed(self, mode: str) -> None:
        if mode == "INSERT":
            self.mode_label.setStyleSheet(
                "background-color: #A3BE8C; color: #14171D; font-weight: bold; "
                "padding: 1px 7px; border-radius: 2px; font-size: 10px;"
            )
        elif mode.startswith(":"):
            self.mode_label.setStyleSheet(
                "background-color: #EBCB8B; color: #14171D; font-weight: bold; "
                "padding: 1px 7px; border-radius: 2px; font-size: 10px;"
            )
        else:
            self.mode_label.setStyleSheet(
                "background-color: #88C0D0; color: #14171D; font-weight: bold; "
                "padding: 1px 7px; border-radius: 2px; font-size: 10px;"
            )
        self.mode_label.setText(mode)

    def _emit_save(self) -> None:
        text = self.editor.toPlainText().strip()
        self.hide()
        self.saved.emit(text, self._color)


# ────────────────────────────────────────────────────────────────────
# Overlay de Ajuda / Atalhos (F1 / g? / :keys) e Info (:info)
# ────────────────────────────────────────────────────────────────────


class _VimViewerEdit(QPlainTextEdit):
    closed = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        txt = event.text()
        mods = event.modifiers()
        sb = self.verticalScrollBar()

        if key in (Qt.Key.Key_Escape, Qt.Key.Key_F1) or txt == "q":
            self.closed.emit()
            return
        if txt == "j" or key == Qt.Key.Key_Down:
            sb.setValue(sb.value() + 36)
            return
        if txt == "k" or key == Qt.Key.Key_Up:
            sb.setValue(sb.value() - 36)
            return
        if txt == "d" and (mods & Qt.KeyboardModifier.ControlModifier):
            sb.setValue(sb.value() + sb.pageStep() // 2)
            return
        if txt == "u" and (mods & Qt.KeyboardModifier.ControlModifier):
            sb.setValue(sb.value() - sb.pageStep() // 2)
            return
        if txt == "g":
            sb.setValue(0)
            return
        if txt == "G":
            sb.setValue(sb.maximum())
            return
        super().keyPressEvent(event)


class HelpOverlay(QFrame):
    """Overlay centralizado para guia de atalhos ou metadados do documento."""

    closed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("OverlayFrame")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.title_label = QLabel("ZathVim — Atalhos")
        self.title_label.setObjectName("OverlayTitle")
        layout.addWidget(self.title_label)

        self.text_view = _VimViewerEdit()
        self.text_view.setObjectName("OverlayContent")
        self.text_view.setReadOnly(True)
        self.text_view.closed.connect(self.closed.emit)
        layout.addWidget(self.text_view, stretch=1)

        footer = QLabel("j/k rolar • Ctrl+d/u meia tela • g/G início/fim • Esc/q/F1 fechar")
        footer.setObjectName("PanelHint")
        layout.addWidget(footer)
        self.hide()

    def show_content(self, title: str, text: str) -> None:
        self.title_label.setText(title)
        self.text_view.setPlainText(text)
        self.text_view.verticalScrollBar().setValue(0)
        self.show()
        self.raise_()
        self.text_view.setFocus(Qt.FocusReason.ShortcutFocusReason)
