"""Exportação e importação de anotações embutidas no PDF via pypdf (padrão ISO 32000).

Compatível com Okular, Evince, Zathura, Acrobat e Preview — com suporte completo
a Unicode (acentos/português) e QuadPoints exatos para highlights multilinha.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import os
import shutil
import tempfile

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    TextStringObject,
)

from .config import resolve_color
from .models import DocumentState, Highlight, PageComment


def _hex_to_rgb_floats(hex_color: str) -> list[FloatObject]:
    c = hex_color.lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    r = round(int(c[0:2], 16) / 255.0, 4)
    g = round(int(c[2:4], 16) / 255.0, 4)
    b = round(int(c[4:6], 16) / 255.0, 4)
    return [FloatObject(r), FloatObject(g), FloatObject(b)]


def _rgb_floats_to_hex(rgb) -> str:
    try:
        vals = [float(v) for v in rgb]
        if len(vals) == 3:
            r = max(0, min(255, int(round(vals[0] * 255))))
            g = max(0, min(255, int(round(vals[1] * 255))))
            b = max(0, min(255, int(round(vals[2] * 255))))
            return f"#{r:02X}{g:02X}{b:02X}"
    except Exception:
        pass
    return "yellow"


def _pdf_date_now() -> TextStringObject:
    return TextStringObject(datetime.now().strftime("D:%Y%m%d%H%M%S"))


def export_annotated_pdf(
    state: DocumentState,
    out_path: str | Path,
) -> tuple[Path, int, int]:
    """Grava highlights e comentários como anotações PDF padrão (Highlight + Text).

    Retorna (caminho_saída, qtd_highlights, qtd_page_comments).
    """
    src = Path(state.pdf_path).resolve()
    dst = Path(out_path).expanduser().resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)

    reader = PdfReader(str(src))
    writer = PdfWriter(clone_from=reader)

    hl_count = 0
    pc_count = 0
    date_str = _pdf_date_now()

    for page_idx, page in enumerate(writer.pages):
        mb = page.mediabox
        x_origin = float(mb.left)
        y_origin = float(mb.bottom)
        pw = float(mb.width)
        ph = float(mb.height)

        annots = page.get("/Annots")
        if annots is None:
            annots = ArrayObject()
            page[NameObject("/Annots")] = annots
        else:
            annots = annots.get_object()
            if not isinstance(annots, ArrayObject):
                annots = ArrayObject()
                page[NameObject("/Annots")] = annots

        # 1) Highlights e comentários por seleção
        for hl in state.highlights_on_page(page_idx):
            if not hl.rects:
                continue
            quad_points: list[FloatObject] = []
            x_min, y_min = float("inf"), float("inf")
            x_max, y_max = float("-inf"), float("-inf")

            for x, y, w, h in hl.rects:
                # QtPdf (origem topo-esq, y-down) -> PDF (origem baixo-esq, y-up)
                x1 = x_origin + float(x)
                x2 = x_origin + float(x + w)
                y1 = y_origin + float(ph - (y + h))
                y2 = y_origin + float(ph - y)

                x_min = min(x_min, x1)
                x_max = max(x_max, x2)
                y_min = min(y_min, y1)
                y_max = max(y_max, y2)

                # Ordem padrão PDF spec ISO 32000 QuadPoints:
                # top-left, top-right, bottom-left, bottom-right
                quad_points.extend(
                    [
                        FloatObject(round(x1, 3)),
                        FloatObject(round(y2, 3)),
                        FloatObject(round(x2, 3)),
                        FloatObject(round(y2, 3)),
                        FloatObject(round(x1, 3)),
                        FloatObject(round(y1, 3)),
                        FloatObject(round(x2, 3)),
                        FloatObject(round(y1, 3)),
                    ]
                )

            annot_dict = DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Annot"),
                    NameObject("/Subtype"): NameObject("/Highlight"),
                    NameObject("/Rect"): ArrayObject(
                        [
                            FloatObject(round(x_min, 3)),
                            FloatObject(round(y_min, 3)),
                            FloatObject(round(x_max, 3)),
                            FloatObject(round(y_max, 3)),
                        ]
                    ),
                    NameObject("/QuadPoints"): ArrayObject(quad_points),
                    NameObject("/C"): ArrayObject(_hex_to_rgb_floats(resolve_color(hl.color))),
                    NameObject("/CA"): FloatObject(0.45),
                    NameObject("/F"): NumberObject(4),  # Print flag
                    NameObject("/T"): TextStringObject("ZathVim"),
                    NameObject("/M"): date_str,
                }
            )
            if hl.comment.strip():
                annot_dict[NameObject("/Contents")] = TextStringObject(hl.comment.strip())

            annots.append(writer._add_object(annot_dict))
            hl_count += 1

        # 2) Comentários por página (sticky notes no canto superior direito)
        for i, pc in enumerate(state.page_comments_on_page(page_idx)):
            top = y_origin + ph - 14.0 - i * 28.0
            rx1 = max(x_origin + 8.0, x_origin + pw - 34.0)
            rx2 = max(x_origin + 32.0, x_origin + pw - 10.0)
            ry1 = max(y_origin + 8.0, top - 24.0)
            ry2 = max(y_origin + 32.0, top)

            note_dict = DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Annot"),
                    NameObject("/Subtype"): NameObject("/Text"),
                    NameObject("/Name"): NameObject("/Note"),
                    NameObject("/Rect"): ArrayObject(
                        [
                            FloatObject(round(rx1, 3)),
                            FloatObject(round(ry1, 3)),
                            FloatObject(round(rx2, 3)),
                            FloatObject(round(ry2, 3)),
                        ]
                    ),
                    NameObject("/C"): ArrayObject(_hex_to_rgb_floats(resolve_color(pc.color))),
                    NameObject("/F"): NumberObject(4),
                    NameObject("/T"): TextStringObject("ZathVim (Página)"),
                    NameObject("/Contents"): TextStringObject(pc.text.strip()),
                    NameObject("/M"): date_str,
                }
            )
            annots.append(writer._add_object(note_dict))
            pc_count += 1

    # Escrita atômica via arquivo temporário
    fd, tmp_name = tempfile.mkstemp(suffix=".pdf", dir=str(dst.parent))
    os.close(fd)
    try:
        with open(tmp_name, "wb") as f:
            writer.write(f)
        shutil.move(tmp_name, str(dst))
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise

    return dst, hl_count, pc_count


def import_pdf_annotations(state: DocumentState) -> tuple[int, int]:
    """Importa highlights (/Highlight) e notas (/Text) já presentes no PDF via pypdf."""
    src = Path(state.pdf_path).resolve()
    reader = PdfReader(str(src))

    existing_hl_keys = {
        (h.page, tuple(round(v, 1) for r in h.rects[:1] for v in r), h.comment.strip())
        for h in state.highlights
    }
    existing_pc_keys = {(c.page, c.text.strip()) for c in state.page_comments}

    added_hl = 0
    added_pc = 0

    for page_idx, page in enumerate(reader.pages):
        annots = page.get("/Annots")
        if not annots:
            continue
        mb = page.mediabox
        x_origin = float(mb.left)
        y_origin = float(mb.bottom)
        ph = float(mb.height)

        for ref in annots:
            try:
                annot = ref.get_object()
            except Exception:
                continue
            if not isinstance(annot, dict):
                continue

            subtype = str(annot.get("/Subtype", ""))
            contents = str(annot.get("/Contents", "") or "").strip()
            color = _rgb_floats_to_hex(annot.get("/C")) if "/C" in annot else "yellow"

            if subtype == "/Highlight":
                rects: list[list[float]] = []
                qp = annot.get("/QuadPoints")
                if qp is not None:
                    vals = [float(v) for v in qp]
                    for i in range(0, len(vals) - 7, 8):
                        xs = [vals[i] - x_origin, vals[i + 2] - x_origin, vals[i + 4] - x_origin, vals[i + 6] - x_origin]
                        ys = [
                            ph - (vals[i + 1] - y_origin),
                            ph - (vals[i + 3] - y_origin),
                            ph - (vals[i + 5] - y_origin),
                            ph - (vals[i + 7] - y_origin),
                        ]
                        x0, x1 = min(xs), max(xs)
                        y0, y1 = min(ys), max(ys)
                        rects.append([x0, y0, max(1.0, x1 - x0), max(1.0, y1 - y0)])
                elif "/Rect" in annot:
                    rv = [float(v) for v in annot["/Rect"]]
                    if len(rv) == 4:
                        x0, x1 = min(rv[0], rv[2]) - x_origin, max(rv[0], rv[2]) - x_origin
                        y0 = ph - (max(rv[1], rv[3]) - y_origin)
                        y1 = ph - (min(rv[1], rv[3]) - y_origin)
                        rects.append([x0, y0, max(1.0, x1 - x0), max(1.0, y1 - y0)])

                if not rects:
                    continue
                key = (page_idx, tuple(round(v, 1) for v in rects[0]), contents)
                if key in existing_hl_keys:
                    continue

                state.highlights.append(
                    Highlight(
                        page=page_idx,
                        start_index=-1,
                        end_index=-1,
                        text=contents if contents and len(contents) < 60 else "(trecho destacado importado)",
                        rects=rects,
                        color=color,
                        comment=contents,
                    )
                )
                existing_hl_keys.add(key)
                added_hl += 1

            elif subtype == "/Text" and contents:
                key = (page_idx, contents)
                if key in existing_pc_keys:
                    continue
                state.page_comments.append(
                    PageComment(
                        page=page_idx,
                        text=contents,
                        color=color if color != "yellow" else "blue",
                    )
                )
                existing_pc_keys.add(key)
                added_pc += 1

    return added_hl, added_pc
