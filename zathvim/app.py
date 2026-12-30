"""Bootstrap da aplicação Qt."""

from __future__ import annotations

import argparse
import sys

from PySide6.QtWidgets import QApplication

from . import __app_name__, __version__
from .main_window import MainWindow


def _parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(
        prog="zathvim",
        description="Leitor de PDF estilo Zathura com ideologia Vim, highlights e comentários.",
    )
    parser.add_argument(
        "pdf",
        nargs="?",
        help="Caminho do arquivo PDF a abrir.",
    )
    parser.add_argument(
        "-p",
        "--page",
        type=int,
        default=None,
        help="Página inicial (base 1).",
    )
    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"{__app_name__} {__version__}",
    )
    return parser.parse_known_args(argv)


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    parsed, qt_args = _parse_args(raw)

    app = QApplication(sys.argv[:1] + qt_args)
    app.setApplicationName(__app_name__)
    app.setOrganizationName("ZathVim")

    win = MainWindow(initial_pdf=parsed.pdf)
    if parsed.page is not None and win.doc.pageCount() > 0:
        win.canvas.jump_to_page(max(0, parsed.page - 1), 0.0)
    win.show()
    return app.exec()
