"""Gera um PDF multipágina de exemplo para testes e demonstração do ZathVim."""

from __future__ import annotations

from pathlib import Path
from PySide6.QtCore import QMarginsF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPageSize, QPainter, QPdfWriter


PAGES = [
    (
        "1. Introdução ao ZathVim",
        [
            "O ZathVim combina a leveza e os atalhos clássicos do Zathura com a",
            "ergonomia modal do Vim para leitura técnica e estudo de PDFs.",
            "",
            "Você pode navegar páginas inteiras sem jamais tirar as mãos do teclado:",
            "use h, j, k, l para rolar, J e K para avançar ou voltar páginas, gg e G",
            "para saltar ao início ou ao fim do documento, e Ctrl+o / Ctrl+i para",
            "percorrer o histórico de saltos.",
            "",
            "No modo Visual (v ou V), selecione qualquer trecho usando movimentos Vim",
            "como w, b, e, 0, $, iw, il e f<char>. Em seguida pressione m para destacar",
            "ou c para criar um comentário vinculado exatamente à seleção.",
        ],
    ),
    (
        "2. Highlights e Comentários por Seleção",
        [
            "Destaques visuais ajudam a estruturar revisões bibliográficas e notas.",
            "Cada highlight mantém suas coordenadas exatas em pontos PDF, preservando",
            "alinhamento mesmo quando você rotaciona a página ou ativa o modo escuro.",
            "",
            "Quando um destaque possui um comentário por seleção, o leitor exibe um",
            "marcador [C] discreto ao lado do trecho e o lista no painel lateral (ca).",
            "",
            "Experimente alternar cores com ,1 até ,6 (amarelo, verde, azul, rosa,",
            "laranja e roxo) ou pressionar t dentro do modo Visual.",
        ],
    ),
    (
        "3. Comentários por Página e Persistência",
        [
            "Comentários por página servem para resumos executivos, dúvidas gerais ou",
            "referências cruzadas válidas para toda a folha atual.",
            "",
            "Pressione cp para criar ou editar o comentário da página atual, ou cP para",
            "adicionar um novo comentário extra. O badge [P:N] aparece no canto",
            "superior direito da página.",
            "",
            "Tudo é salvo automaticamente em JSON indexado pelo SHA-256 do arquivo,",
            "e pode ser exportado como PDF real anotado (:export-pdf) ou Markdown",
            "estruturado (:export-md).",
        ],
    ),
    (
        "4. Busca, Recolor e Modo Página Dupla",
        [
            "Use / e ? para pesquisar termos no documento e n / N para saltar entre",
            "ocorrências. O comando :hl-search (ou ,s) transforma os resultados da",
            "página atual em highlights persistentes.",
            "",
            "Ative o modo escuro instantâneo com Ctrl+r, alterne página dupla com d,",
            "ajuste à janela com a ou à largura com s, e pressione F1 ou g? para",
            "consultar o guia completo de atalhos a qualquer momento.",
        ],
    ),
]


def build_sample_pdf(out_path: str | Path) -> Path:
    app = QGuiApplication.instance() or QGuiApplication([])
    out = Path(out_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    writer = QPdfWriter(str(out))
    writer.setTitle("Guia de Exemplo — ZathVim")
    writer.setCreator("ZathVim")
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(24, 24, 24, 24))
    writer.setResolution(96)

    painter = QPainter(writer)
    page_w = writer.width()

    title_font = QFont("DejaVu Sans", 18, QFont.Weight.Bold)
    body_font = QFont("DejaVu Sans", 10)
    foot_font = QFont("DejaVu Sans", 9)

    for idx, (heading, lines) in enumerate(PAGES):
        if idx > 0:
            writer.newPage()

        # Cabeçalho
        painter.setFont(title_font)
        painter.setPen(QColor("#1E3A5F"))
        painter.drawText(QRectF(36, 44, page_w - 72, 42), Qt.AlignmentFlag.AlignLeft, heading)

        # Linha divisória
        painter.setPen(QColor("#88C0D0"))
        painter.drawLine(36, 92, page_w - 36, 92)

        # Corpo
        painter.setFont(body_font)
        painter.setPen(QColor("#22262E"))
        y = 122
        for line in lines:
            if line:
                painter.drawText(QRectF(36, y, page_w - 72, 26), Qt.AlignmentFlag.AlignLeft, line)
                y += 24
            else:
                y += 14

        # Caixa de destaque demonstrativa
        y += 24
        painter.fillRect(QRectF(36, y, page_w - 72, 78), QColor("#F0F4F8"))
        painter.setPen(QColor("#5E81AC"))
        painter.drawRect(QRectF(36, y, page_w - 72, 78))
        painter.setPen(QColor("#2E3440"))
        painter.setFont(QFont("DejaVu Sans", 9, QFont.Weight.DemiBold))
        painter.drawText(
            QRectF(52, y + 12, page_w - 104, 58),
            Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap,
            f"Dica da página {idx + 1}: pressione v para selecionar texto, m para destacar, c para comentar a seleção ou cp para comentar esta página.",
        )

        # Rodapé
        painter.setFont(foot_font)
        painter.setPen(QColor("#6E7781"))
        painter.drawText(
            QRectF(36, writer.height() - 36, page_w - 72, 24),
            Qt.AlignmentFlag.AlignRight,
            f"ZathVim Sample PDF — Página {idx + 1} de {len(PAGES)}",
        )

    painter.end()
    return out


if __name__ == "__main__":
    p = build_sample_pdf(Path(__file__).resolve().parent.parent / "exemplo_zathvim.pdf")
    print("PDF de exemplo gerado em:", p)
