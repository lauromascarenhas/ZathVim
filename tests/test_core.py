"""Testes unitários e de integração (headless) para o ZathVim."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from zathvim.config import Settings
from zathvim.main_window import MainWindow
from zathvim.models import DocumentState, Highlight, PageComment, UndoStack
from zathvim.pdf_export import export_annotated_pdf, import_pdf_annotations
from zathvim.storage import export_markdown, import_state_json, save_document_state
from tests.make_sample import build_sample_pdf


def send_key(widget, key: Qt.Key, text: str = "", mods=Qt.KeyboardModifier.NoModifier) -> None:
    ev = QKeyEvent(QKeyEvent.Type.KeyPress, key, mods, text)
    QApplication.sendEvent(widget, ev)


def send_text(widget, chars: str) -> None:
    for ch in chars:
        if ch.isupper():
            send_key(widget, getattr(Qt.Key, f"Key_{ch}", Qt.Key.Key_unknown), ch, Qt.KeyboardModifier.ShiftModifier)
        elif ch.islower():
            send_key(widget, getattr(Qt.Key, f"Key_{ch.upper()}", Qt.Key.Key_unknown), ch)
        elif ch == " ":
            send_key(widget, Qt.Key.Key_Space, " ")
        elif ch == "]":
            send_key(widget, Qt.Key.Key_BracketRight, "]")
        elif ch == "[":
            send_key(widget, Qt.Key.Key_BracketLeft, "[")
        elif ch == ",":
            send_key(widget, Qt.Key.Key_Comma, ",")
        elif ch == "'":
            send_key(widget, Qt.Key.Key_Apostrophe, "'")
        elif ch == ":":
            send_key(widget, Qt.Key.Key_Colon, ":")
        elif ch == "/":
            send_key(widget, Qt.Key.Key_Slash, "/")
        elif ch == "?":
            send_key(widget, Qt.Key.Key_Question, "?")
        elif ch == "+":
            send_key(widget, Qt.Key.Key_Plus, "+")
        elif ch == "-":
            send_key(widget, Qt.Key.Key_Minus, "-")
        elif ch == "=":
            send_key(widget, Qt.Key.Key_Equal, "=")
        elif ch == "$":
            send_key(widget, Qt.Key.Key_Dollar, "$")
        elif ch == "0":
            send_key(widget, Qt.Key.Key_0, "0")
        elif ch.isdigit():
            send_key(widget, getattr(Qt.Key, f"Key_{ch}"), ch)
        else:
            send_key(widget, Qt.Key.Key_unknown, ch)


def test_settings_and_models() -> None:
    s = Settings()
    ok, _ = s.set_option("recolor")
    assert ok and s.recolor is True
    ok, _ = s.set_option("dual-page", "2")
    assert ok and s.dual_page is True
    ok, _ = s.set_option("highlight-color", "purple")
    assert ok and s.highlight_color == "purple"
    ok, _ = s.set_option("highlight-color", "invalid_color")
    assert not ok

    st = DocumentState(pdf_path="/tmp/a.pdf", pdf_sha256="abc")
    undo = UndoStack()
    undo.push("add hl", st)
    hl = Highlight(page=0, start_index=0, end_index=5, text="Hello", rects=[[10, 20, 40, 12]], color="green")
    st.highlights.append(hl)
    assert len(st.highlights) == 1
    assert undo.undo(st) == "add hl"
    assert len(st.highlights) == 0
    assert undo.redo(st) == "add hl"
    assert len(st.highlights) == 1
    print("[OK] test_settings_and_models")


def test_storage_and_markdown(tmp_dir: Path) -> None:
    st = DocumentState(pdf_path="/tmp/demo.pdf", pdf_sha256="deadbeef")
    st.highlights.append(
        Highlight(page=0, start_index=0, end_index=10, text="Trecho simples", rects=[[10, 20, 80, 12]], color="yellow")
    )
    st.highlights.append(
        Highlight(
            page=1,
            start_index=5,
            end_index=25,
            text="Trecho comentado",
            rects=[[10, 40, 100, 12]],
            color="pink",
            comment="Excelente argumento!",
        )
    )
    st.page_comments.append(PageComment(page=0, text="Revisar seção 1.2", color="blue"))

    json_file = tmp_dir / "state.json"
    save_document_state(st, target_path=json_file)
    assert json_file.exists()

    st2 = DocumentState(pdf_path="/tmp/demo.pdf", pdf_sha256="deadbeef")
    ah, ap = import_state_json(json_file, st2)
    assert (ah, ap) == (2, 1)

    md_file = tmp_dir / "notas.md"
    export_markdown(st, md_file, doc_title="Demo")
    md_text = md_file.read_text(encoding="utf-8")
    assert "# Notas — Demo" in md_text
    assert "Revisar seção 1.2" in md_text
    assert "Excelente argumento!" in md_text
    assert "Trecho simples" in md_text
    print("[OK] test_storage_and_markdown")


def test_mainwindow_and_poppler_roundtrip(tmp_dir: Path) -> None:
    app = QApplication.instance() or QApplication([])
    pdf_path = tmp_dir / "sample.pdf"
    build_sample_pdf(pdf_path)

    win = MainWindow(initial_pdf=str(pdf_path))
    win.settings.auto_save = False  # não polui ~/.local durante testes
    win.settings.recolor = False
    win.settings.dual_page = False
    win.show()
    app.processEvents()

    assert win.doc.pageCount() == 4
    assert win.canvas.current_page == 0

    # Navegação Zathura: J / K / G / gg / 3G / Marks / Jumplist
    send_text(win, "J")
    assert win.canvas.current_page == 1
    send_text(win, "K")
    assert win.canvas.current_page == 0
    send_text(win, "G")
    assert win.canvas.current_page == 3
    send_text(win, "gg")
    assert win.canvas.current_page == 0
    send_text(win, "3G")
    assert win.canvas.current_page == 2

    # Marca 'a na página 3 e salto de volta após ir para p.1
    send_text(win, "ma")
    assert "a" in win.state.marks and win.state.marks["a"].page == 2
    send_text(win, "gg")
    assert win.canvas.current_page == 0
    send_text(win, "'a")
    assert win.canvas.current_page == 2

    # Zoom / Rotação / Dual-page / Recolor
    send_text(win, "gg")
    z0 = win.canvas.zoom
    send_text(win, "+")
    assert win.canvas.zoom > z0
    send_text(win, "z0")
    assert abs(win.canvas.zoom - 1.0) < 0.01
    send_text(win, "r")
    assert win.canvas.rotation == 90
    send_text(win, "gr")
    assert win.canvas.rotation == 0
    send_text(win, "d")
    assert win.settings.dual_page is True
    send_text(win, "d")
    assert win.settings.dual_page is False
    send_key(win, Qt.Key.Key_R, "r", Qt.KeyboardModifier.ControlModifier)
    assert win.settings.recolor is True
    send_key(win, Qt.Key.Key_R, "r", Qt.KeyboardModifier.ControlModifier)
    assert win.settings.recolor is False

    # 1) Testa que v / V / CARET / VISUAL NÃO mudam as dimensões da janela!
    initial_size = (win.width(), win.height())
    # Também força uma janela mais estreita (ex: 760px) para garantir que mensagens longas truncam sem expandir
    win.resize(760, 620)
    app.processEvents()
    narrow_size = (win.width(), win.height())

    send_text(win, ",2")  # verde
    assert win.settings.highlight_color == "green"
    send_text(win, "v")
    app.processEvents()
    assert win.mode == "CARET"
    assert win.canvas.caret_only is True
    assert win.canvas.visual_rects == []
    assert (win.width(), win.height()) == narrow_size, f"Janela mudou de tamanho em CARET: {narrow_size} -> {(win.width(), win.height())}"

    # Move cursor livremente até o meio da página SEM selecionar nada do topo!
    send_text(win, "2j")
    send_text(win, "2w")
    app.processEvents()
    assert win.canvas.caret_only is True
    assert win.canvas.visual_rects == []
    assert (win.width(), win.height()) == narrow_size

    # Agora ancora a seleção EXATAMENTE aqui com 'v', seleciona 2 palavras e destaca!
    send_text(win, "v")
    app.processEvents()
    assert win.mode == "VISUAL"
    assert win.canvas.caret_only is False
    send_text(win, "2e")
    app.processEvents()
    assert (win.width(), win.height()) == narrow_size, f"Janela mudou de tamanho em VISUAL: {narrow_size} -> {(win.width(), win.height())}"

    # Screenshot do modo VISUAL no meio da página antes de confirmar
    shot_dir = Path(os.environ.get("ZATHVIM_SHOT_DIR", str(tmp_dir)))
    shot_dir.mkdir(parents=True, exist_ok=True)
    win.grab().save(str(shot_dir / "preview_visual_mid.png"))

    send_text(win, "m")
    app.processEvents()
    assert win.mode == "NORMAL"
    assert (win.width(), win.height()) == narrow_size
    assert len(win.state.highlights) == 1
    hl0 = win.state.highlights[0]
    assert hl0.color == "green"
    assert not hl0.is_commented
    # Garante que NÃO começou no início da página ("1. Introdução")!
    assert not hl0.text.startswith("1. Introdução"), f"Highlight começou no topo indevidamente: {hl0.text!r}"
    print("   Highlight posicionado no meio:", repr(hl0.text))

    # Restaura tamanho padrão para demais capturas
    win.resize(*initial_size)
    app.processEvents()

    # 2) Testa V (modo linha com cursor livre) + verifica tamanho estável
    before_v_line = (win.width(), win.height())
    send_text(win, "V")
    app.processEvents()
    assert win.mode == "CARET" and win.canvas.visual_line_mode is True
    send_text(win, "j")
    app.processEvents()
    assert (win.width(), win.height()) == before_v_line
    win.grab().save(str(shot_dir / "preview_caret_line.png"))
    send_key(win, Qt.Key.Key_Escape)
    assert win.mode == "NORMAL"
    assert (win.width(), win.height()) == before_v_line

    # 3) Comentário por seleção com cursor livre (cs -> 3j -> w -> v -> 2e -> Enter -> texto -> Ctrl+S)
    send_text(win, ",1")  # amarelo
    send_text(win, "cs")
    assert win.mode == "C-CMT"
    send_text(win, "3j")
    send_text(win, "w")
    send_text(win, "v")
    assert win.mode == "V-CMT"
    send_text(win, "2e")
    send_key(win, Qt.Key.Key_Return)
    assert win.mode == "COMMENT"
    win.comment_overlay.editor.setPlainText("Comentário de seleção via teclado!")
    send_key(win.comment_overlay.editor, Qt.Key.Key_S, "s", Qt.KeyboardModifier.ControlModifier)
    assert win.mode == "NORMAL"
    assert len(win.state.highlights) == 2
    assert win.state.highlights[1].is_commented
    assert "seleção via teclado" in win.state.highlights[1].comment
    print("   Comentário seleção:", repr(win.state.highlights[1].text))

    # 3) Comentário por página (cp -> texto -> Esc -> ZZ)
    send_text(win, "J")  # vai para página 2
    send_text(win, "cp")
    assert win.mode == "COMMENT"
    win.comment_overlay.editor.setPlainText("Resumo da página 2 feito no editor Vim.")
    send_key(win.comment_overlay.editor, Qt.Key.Key_Escape)
    assert win.comment_overlay.editor.vim_mode == "NORMAL"
    send_text(win.comment_overlay.editor, "ZZ")
    assert win.mode == "NORMAL"
    assert len(win.state.page_comments) == 1
    assert win.state.page_comments[0].page == 1

    # Undo / Redo (u / U)
    send_text(win, "u")
    assert len(win.state.page_comments) == 0
    send_text(win, "U")
    assert len(win.state.page_comments) == 1

    # Navegação entre anotações (]h, ]c, ]p)
    send_text(win, "]p")
    assert win.canvas.current_page == 1
    send_text(win, "]h")
    assert win.canvas.focused_annot_id is not None

    # Painel lateral de Anotações (ca -> Esc)
    send_text(win, "ca")
    assert win.mode == "ANNOTS"
    assert win.annots_panel.isVisible()
    assert win.annots_panel.list_widget.count() == 3
    send_key(win.annots_panel.list_widget, Qt.Key.Key_Escape)
    assert win.mode == "NORMAL"
    assert not win.annots_panel.isVisible()

    # Guia de atalhos (F1 -> Esc)
    send_key(win, Qt.Key.Key_F1)
    assert win.mode == "HELP"
    assert win.help_overlay.isVisible()
    send_key(win.help_overlay.text_view, Qt.Key.Key_Escape)
    assert win.mode == "NORMAL"

    # Busca via comando
    win.start_search("ZathVim", direction=1)
    app.processEvents()
    # Aguarda brevemente caso QPdfSearchModel finalize de forma assíncrona
    for _ in range(30):
        if win.canvas.search_results:
            break
        QTest.qWait(40)
        app.processEvents()
    assert len(win.canvas.search_results) >= 1, "Busca deveria encontrar 'ZathVim'"

    # Sumário / Índice (Tab -> Esc)
    send_key(win, Qt.Key.Key_Tab)
    assert win.mode == "INDEX"
    assert win.toc_panel.isVisible()
    send_key(win.toc_panel.tree, Qt.Key.Key_Escape)
    assert win.mode == "NORMAL"
    assert not win.toc_panel.isVisible()

    # Exportar PDF com Poppler e re-importar em novo estado!
    exported_pdf = tmp_dir / "sample_anotado.pdf"
    dst, hl_n, pc_n = export_annotated_pdf(win.state, exported_pdf)
    assert dst.exists() and hl_n == 2 and pc_n == 1

    fresh = DocumentState(pdf_path=str(dst))
    imp_hl, imp_pc = import_pdf_annotations(fresh)
    assert imp_hl == 2 and imp_pc == 1
    assert any("seleção via teclado" in h.comment for h in fresh.highlights)
    assert any("Resumo da página 2" in c.text for c in fresh.page_comments)

    # Captura PNG de inspeção visual (claro + escuro + painel de anotações)
    shot_dir = Path(os.environ.get("ZATHVIM_SHOT_DIR", str(tmp_dir)))
    shot_dir.mkdir(parents=True, exist_ok=True)
    win.canvas.jump_to_page(0, 0.0)
    win.canvas.set_adjust_mode("width")
    app.processEvents()
    shot_light = shot_dir / "preview_light.png"
    win.grab().save(str(shot_light))

    win.toggle_recolor()
    send_text(win, "ca")  # abre painel de anotações no modo escuro!
    app.processEvents()
    shot_dark = shot_dir / "preview_dark.png"
    win.grab().save(str(shot_dark))

    win.close()
    print(f"[OK] test_mainwindow_and_poppler_roundtrip (search={len(win.canvas.search_results)}, shots: {shot_light.name}, {shot_dark.name})")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="zathvim_test_") as td:
        tmp = Path(td)
        test_settings_and_models()
        test_storage_and_markdown(tmp)
        test_mainwindow_and_poppler_roundtrip(tmp)
    print("\nTODOS OS TESTES PASSARAM!")
