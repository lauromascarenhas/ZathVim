"""Estilos visuais minimalistas inspirados em Zathura / Nord / Gruvbox."""

from __future__ import annotations

STYLESHEET = """
QMainWindow {
    background-color: #14171D;
    color: #ECEFF4;
}

QWidget {
    font-family: "JetBrains Mono", "Fira Code", "DejaVu Sans Mono", "Monospace";
    color: #D8DEE9;
}

QScrollArea {
    border: none;
    background-color: #14171D;
}

QScrollBar:vertical {
    background: #14171D;
    width: 6px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: #3B4252;
    min-height: 28px;
    border-radius: 3px;
}
QScrollBar::handle:vertical:hover {
    background: #5E81AC;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}

QScrollBar:horizontal {
    background: #14171D;
    height: 6px;
    margin: 0;
}
QScrollBar::handle:horizontal {
    background: #3B4252;
    min-width: 28px;
    border-radius: 3px;
}
QScrollBar::handle:horizontal:hover {
    background: #5E81AC;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}

QSplitter::handle {
    background-color: #2E3440;
    width: 1px;
}

/* Statusbar estilo Zathura */
#StatusBar {
    background-color: #1A1E26;
    border-top: 1px solid #2E3440;
    padding: 0px 6px;
}
#StatusBar QLabel {
    font-size: 12px;
    padding: 3px 6px;
    color: #D8DEE9;
}
#ModeBadge {
    font-weight: bold;
    border-radius: 2px;
    padding: 2px 8px;
    font-size: 11px;
}

/* Inputbar (comando :, busca /, ?) */
#InputBar {
    background-color: #11141A;
    border-top: 1px solid #2E3440;
}
#InputPrefix {
    color: #88C0D0;
    font-weight: bold;
    font-size: 12px;
    padding: 4px 2px 4px 8px;
}
#InputEdit {
    background-color: transparent;
    border: none;
    color: #ECEFF4;
    font-size: 12px;
    padding: 4px 6px;
    selection-background-color: #4C566A;
}

/* Painéis laterais (TOC e Anotações) */
#SidePanel {
    background-color: #1A1E26;
    border-right: 1px solid #2E3440;
}
#PanelHeader {
    background-color: #212630;
    color: #88C0D0;
    font-size: 12px;
    font-weight: bold;
    padding: 7px 10px;
    border-bottom: 1px solid #2E3440;
}
#PanelHint {
    background-color: #161920;
    color: #7B8599;
    font-size: 10px;
    padding: 5px 8px;
    border-top: 1px solid #2E3440;
}
#PanelFilter {
    background-color: #14171D;
    border: none;
    border-bottom: 1px solid #2E3440;
    color: #ECEFF4;
    font-size: 12px;
    padding: 5px 8px;
}
#PanelFilter:focus {
    border-bottom: 1px solid #88C0D0;
}

QTreeWidget, QListWidget {
    background-color: #1A1E26;
    border: none;
    outline: none;
    font-size: 12px;
    color: #D8DEE9;
}
QTreeWidget::item, QListWidget::item {
    padding: 5px 8px;
    border-bottom: 1px solid #222731;
}
QTreeWidget::item:selected, QListWidget::item:selected {
    background-color: #2E384A;
    color: #ECEFF4;
    border-left: 2px solid #88C0D0;
}
QTreeWidget::item:hover, QListWidget::item:hover {
    background-color: #232834;
}

/* Editor flutuante de comentário */
#CommentEditorFrame {
    background-color: #1E222B;
    border: 1px solid #88C0D0;
    border-radius: 6px;
}
#CommentTitle {
    color: #88C0D0;
    font-weight: bold;
    font-size: 12px;
}
#CommentQuote {
    color: #A3BE8C;
    background-color: #171A21;
    border-left: 3px solid #EBCB8B;
    padding: 6px 8px;
    font-size: 11px;
    border-radius: 2px;
}
#CommentTextEdit {
    background-color: #14171D;
    border: 1px solid #3B4252;
    border-radius: 4px;
    color: #ECEFF4;
    font-size: 12px;
    padding: 6px;
    selection-background-color: #4C566A;
}
#CommentTextEdit:focus {
    border: 1px solid #88C0D0;
}
#CommentFooter {
    color: #8A94A8;
    font-size: 11px;
}

/* Overlay de ajuda / info */
#OverlayFrame {
    background-color: #1B1F27;
    border: 1px solid #4C566A;
    border-radius: 6px;
}
#OverlayTitle {
    color: #EBCB8B;
    font-weight: bold;
    font-size: 14px;
    padding: 8px 12px;
    border-bottom: 1px solid #2E3440;
}
#OverlayContent {
    background-color: #1B1F27;
    border: none;
    color: #D8DEE9;
    font-size: 12px;
    padding: 8px;
}

/* Tooltip de conclusão de comandos */
#CompletionList {
    background-color: #1B1F27;
    border-top: 1px solid #3B4252;
    color: #D8DEE9;
    font-size: 12px;
}
#CompletionList::item {
    padding: 3px 10px;
}
#CompletionList::item:selected {
    background-color: #3B4252;
    color: #ECEFF4;
}
"""


MODE_COLORS: dict[str, tuple[str, str]] = {
    "NORMAL": ("#88C0D0", "#14171D"),
    "CARET": ("#81A1C1", "#14171D"),
    "C-HL": ("#A3BE8C", "#14171D"),
    "C-CMT": ("#B48EAD", "#14171D"),
    "VISUAL": ("#EBCB8B", "#14171D"),
    "V-LINE": ("#D08770", "#14171D"),
    "V-HL": ("#A3BE8C", "#14171D"),
    "V-CMT": ("#B48EAD", "#14171D"),
    "HINT": ("#EBCB8B", "#14171D"),
    "INDEX": ("#81A1C1", "#14171D"),
    "ANNOTS": ("#B48EAD", "#14171D"),
    "COMMAND": ("#88C0D0", "#14171D"),
    "SEARCH": ("#EBCB8B", "#14171D"),
    "MARK": ("#A3BE8C", "#14171D"),
    "JUMP": ("#A3BE8C", "#14171D"),
    "COMMENT": ("#B48EAD", "#14171D"),
    "HELP": ("#81A1C1", "#14171D"),
    "PRESENT": ("#4C566A", "#ECEFF4"),
}
