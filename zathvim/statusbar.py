"""Statusbar estilo Zathura e Inputbar Vim (:, /, ?) com autocompletar e histórico."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QKeyEvent, QPainter
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .config import HIGHLIGHT_COLORS, resolve_color
from .keybinds import COMMANDS, SET_OPTIONS
from .theme import MODE_COLORS


class _ElidedLabel(QLabel):
    """QLabel que nunca força o redimensionamento da janela (trunca com '...')."""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self._full_text = text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self) -> QSize:
        return QSize(0, super().sizeHint().height())

    def setText(self, text: str) -> None:
        self._full_text = text or ""
        self.setToolTip(self._full_text)
        super().setText(self._full_text)
        self.update()

    def text(self) -> str:
        return self._full_text

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        rect = self.contentsRect()
        elided = self.fontMetrics().elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, max(0, rect.width())
        )
        painter.drawText(rect, int(self.alignment() | Qt.AlignmentFlag.AlignVCenter), elided)


class ZathStatusBar(QWidget):
    """Barra de status compacta inspirada no Zathura."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("StatusBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(26)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 6, 2)
        layout.setSpacing(6)

        self.mode_badge = QLabel("NORMAL")
        self.mode_badge.setObjectName("ModeBadge")
        self.mode_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.mode_badge.setFixedWidth(78)
        layout.addWidget(self.mode_badge)

        self.file_label = _ElidedLabel("Nenhum arquivo aberto")
        layout.addWidget(self.file_label, stretch=2)

        self.message_label = _ElidedLabel("")
        self.message_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.message_label.setStyleSheet("color: #EBCB8B; font-weight: bold;")
        layout.addWidget(self.message_label, stretch=3)

        self.pending_label = _ElidedLabel("")
        self.pending_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.pending_label.setStyleSheet("color: #D08770; font-weight: bold;")
        self.pending_label.setMaximumWidth(220)
        layout.addWidget(self.pending_label, stretch=1)

        self.color_label = QLabel("●")
        self.color_label.setToolTip("Cor ativa de highlight")
        layout.addWidget(self.color_label)

        self.annot_label = QLabel("")
        self.annot_label.setStyleSheet("color: #B48EAD;")
        layout.addWidget(self.annot_label)

        self.flags_label = QLabel("")
        self.flags_label.setStyleSheet("color: #81A1C1;")
        layout.addWidget(self.flags_label)

        self.zoom_label = QLabel("100%")
        self.zoom_label.setStyleSheet("color: #A3BE8C;")
        layout.addWidget(self.zoom_label)

        self.page_label = QLabel("[0/0]")
        self.page_label.setStyleSheet("color: #ECEFF4; font-weight: bold;")
        layout.addWidget(self.page_label)

        self.set_mode("NORMAL")

    def set_mode(self, mode: str) -> None:
        bg, fg = MODE_COLORS.get(mode, ("#4C566A", "#ECEFF4"))
        self.mode_badge.setText(mode)
        self.mode_badge.setStyleSheet(
            f"background-color: {bg}; color: {fg}; font-weight: bold; "
            f"border-radius: 2px; padding: 2px 4px; font-size: 11px;"
        )

    def set_file_info(self, text: str) -> None:
        self.file_label.setText(text)

    def set_message(self, msg: str, is_error: bool = False) -> None:
        col = "#BF616A" if is_error else "#EBCB8B"
        self.message_label.setStyleSheet(f"color: {col}; font-weight: bold;")
        self.message_label.setText(msg)

    def set_pending(self, text: str) -> None:
        self.pending_label.setText(text)

    def set_highlight_color(self, color_name: str) -> None:
        hx = resolve_color(color_name)
        self.color_label.setStyleSheet(f"color: {hx}; font-size: 14px; padding: 0 2px;")
        self.color_label.setText("●")

    def set_annot_counts(self, hl: int, sel_c: int, page_c: int) -> None:
        total = hl + sel_c + page_c
        if total == 0:
            self.annot_label.setText("")
            return
        self.annot_label.setText(f"H:{hl} S:{sel_c} P:{page_c}")

    def set_flags(self, flags: str) -> None:
        self.flags_label.setText(flags)

    def set_zoom(self, zoom: float, adjust_mode: str = "manual") -> None:
        pct = int(round(zoom * 100))
        tag = {"width": "W", "best-fit": "F"}.get(adjust_mode, "")
        self.zoom_label.setText(f"{pct}%{(' ' + tag) if tag else ''}")

    def set_page(self, page_1based: int, total: int, label: str = "") -> None:
        if label and label != str(page_1based):
            self.page_label.setText(f"[{label} ({page_1based}/{total})]")
        else:
            self.page_label.setText(f"[{page_1based}/{total}]")


class _CommandLineEdit(QLineEdit):
    """QLineEdit com suporte a Tab, Up/Down (histórico), Ctrl+P/N, Esc e Ctrl+C."""

    tabPressed = Signal(bool)       # reverse?
    historyStep = Signal(int)       # -1 older, +1 newer
    cancelled = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        if key == Qt.Key.Key_Tab:
            self.tabPressed.emit(False)
            return
        if key == Qt.Key.Key_Backtab:
            self.tabPressed.emit(True)
            return
        if key == Qt.Key.Key_Escape or (
            key == Qt.Key.Key_C and mods & Qt.KeyboardModifier.ControlModifier
        ):
            self.cancelled.emit()
            return
        if key == Qt.Key.Key_Up or (
            key == Qt.Key.Key_P and mods & Qt.KeyboardModifier.ControlModifier
        ):
            self.historyStep.emit(-1)
            return
        if key == Qt.Key.Key_Down or (
            key == Qt.Key.Key_N and mods & Qt.KeyboardModifier.ControlModifier
        ):
            self.historyStep.emit(1)
            return
        super().keyPressEvent(event)


class VimInputBar(QWidget):
    """Barra inferior para comandos ':' e buscas '/' / '?'."""

    submitted = Signal(str, str)   # prefix (":" | "/" | "?"), text
    cancelled = Signal()
    textChanged = Signal(str, str) # prefix, text

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("InputBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self._prefix: str = ":"
        self._histories: dict[str, list[str]] = {":": [], "/": [], "?": []}
        self._hist_idx: int = -1
        self._hist_draft: str = ""
        self._comp_items: list[tuple[str, str]] = []
        self._comp_idx: int = -1

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.comp_list = QListWidget()
        self.comp_list.setObjectName("CompletionList")
        self.comp_list.setMaximumHeight(170)
        self.comp_list.hide()
        self.comp_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        outer.addWidget(self.comp_list)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        self.prefix_label = QLabel(":")
        self.prefix_label.setObjectName("InputPrefix")
        row.addWidget(self.prefix_label)

        self.edit = _CommandLineEdit()
        self.edit.setObjectName("InputEdit")
        row.addWidget(self.edit, stretch=1)
        outer.addLayout(row)

        self.edit.returnPressed.connect(self._on_submit)
        self.edit.cancelled.connect(self._on_cancel)
        self.edit.tabPressed.connect(self._on_tab)
        self.edit.historyStep.connect(self._on_history)
        self.edit.textEdited.connect(self._on_text_edited)
        self.hide()

    @property
    def prefix(self) -> str:
        return self._prefix

    def activate(self, prefix: str, initial: str = "") -> None:
        self._prefix = prefix
        self._hist_idx = -1
        self._hist_draft = ""
        self._comp_items.clear()
        self._comp_idx = -1
        self.comp_list.hide()
        self.prefix_label.setText(prefix)
        self.edit.setText(initial)
        self.edit.setCursorPosition(len(initial))
        self.show()
        self.edit.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def deactivate(self) -> None:
        self.comp_list.hide()
        self.hide()

    def _on_submit(self) -> None:
        text = self.edit.text()
        if text.strip():
            hist = self._histories.setdefault(self._prefix, [])
            if not hist or hist[-1] != text:
                hist.append(text)
                if len(hist) > 100:
                    hist.pop(0)
        prefix = self._prefix
        self.deactivate()
        self.submitted.emit(prefix, text)

    def _on_cancel(self) -> None:
        self.deactivate()
        self.cancelled.emit()

    def _on_text_edited(self, text: str) -> None:
        self._comp_idx = -1
        self.comp_list.hide()
        self.textChanged.emit(self._prefix, text)

    def _on_history(self, step: int) -> None:
        hist = self._histories.get(self._prefix, [])
        if not hist:
            return
        if self._hist_idx == -1:
            if step < 0:
                self._hist_draft = self.edit.text()
                self._hist_idx = len(hist) - 1
            else:
                return
        else:
            self._hist_idx += step
            if self._hist_idx < 0:
                self._hist_idx = 0
            elif self._hist_idx >= len(hist):
                self._hist_idx = -1
                self.edit.setText(self._hist_draft)
                return
        self.edit.setText(hist[self._hist_idx])
        self.edit.setCursorPosition(len(hist[self._hist_idx]))

    def _build_completions(self, text: str) -> tuple[str, list[tuple[str, str]]]:
        """Retorna (prefixo_mantido, [(inserção, descrição), ...])."""
        if self._prefix != ":":
            return "", []

        stripped = text.lstrip()
        parts = stripped.split(None, 1)

        # Completa nome do comando
        if not parts or (len(parts) == 1 and not text.endswith(" ")):
            q = (parts[0] if parts else "").lower()
            matches = [
                (cmd, desc) for cmd, desc in COMMANDS if cmd.startswith(q)
            ]
            return "", matches

        cmd = parts[0].lower()
        arg = parts[1] if len(parts) > 1 else ""

        # Completa opções do :set
        if cmd == "set" and " " not in arg:
            q = arg.lower()
            return "set ", [(opt, "opção") for opt in SET_OPTIONS if opt.startswith(q)]

        # Completa cores em :hl / :color
        if cmd in ("hl", "color"):
            q = arg.lower()
            return f"{cmd} ", [(c, HIGHLIGHT_COLORS[c]) for c in HIGHLIGHT_COLORS if c.startswith(q)]

        # Completa caminhos de arquivo
        if cmd in ("open", "o", "export-pdf", "write-pdf", "export-md", "export-json", "import-json"):
            try:
                raw_path = Path(arg).expanduser() if arg else Path.cwd()
                if arg.endswith("/") or (arg == ""):
                    base_dir = raw_path if arg else Path.cwd()
                    stem = ""
                else:
                    base_dir = raw_path.parent
                    stem = raw_path.name.lower()
                if base_dir.exists() and base_dir.is_dir():
                    entries = sorted(base_dir.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
                    matches: list[tuple[str, str]] = []
                    for e in entries:
                        if e.name.startswith(".") and not stem.startswith("."):
                            continue
                        if e.name.lower().startswith(stem):
                            suffix = "/" if e.is_dir() else ""
                            matches.append((f"{e}{suffix}", "dir" if e.is_dir() else e.suffix))
                    return f"{cmd} ", matches[:40]
            except OSError:
                pass

        return "", []

    def _on_tab(self, reverse: bool) -> None:
        if self._prefix != ":":
            return
        if not self._comp_items or self._comp_idx == -1:
            base, items = self._build_completions(self.edit.text())
            if not items:
                return
            self._comp_base = base
            self._comp_items = items
            self._comp_idx = len(items) - 1 if reverse else 0
            self.comp_list.clear()
            for val, desc in items:
                label = f"{val:<24}  {desc}" if desc else val
                self.comp_list.addItem(QListWidgetItem(label))
            self.comp_list.show()
        else:
            step = -1 if reverse else 1
            self._comp_idx = (self._comp_idx + step) % len(self._comp_items)

        self.comp_list.setCurrentRow(self._comp_idx)
        chosen = self._comp_items[self._comp_idx][0]
        new_text = f"{self._comp_base}{chosen}"
        self.edit.setText(new_text)
        self.edit.setCursorPosition(len(new_text))
