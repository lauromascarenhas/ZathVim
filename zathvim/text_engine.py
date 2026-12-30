"""Motor de texto por página e movimentos Vim para seleção pelo teclado.

Usa QPdfDocument.getAllText() e QPdfDocument.getSelectionAtIndex() para obter
limites exatos de caracteres/linhas em coordenadas de pontos PDF (origem no topo-esquerdo).
"""

from __future__ import annotations

from dataclasses import dataclass
from PySide6.QtPdf import QPdfDocument


@dataclass
class TextLine:
    start: int  # índice inicial (inclusive)
    end: int    # índice final (inclusive)
    y_top: float
    y_bottom: float
    x_left: float
    x_right: float

    @property
    def y_center(self) -> float:
        return (self.y_top + self.y_bottom) * 0.5


def _poly_to_rect(poly) -> list[float] | None:
    if not poly:
        return None
    xs = [float(p.x()) for p in poly]
    ys = [float(p.y()) for p in poly]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if x1 - x0 <= 0.05 and y1 - y0 <= 0.05:
        return None
    return [x0, y0, max(x1 - x0, 1.0), max(y1 - y0, 1.0)]


def _merge_line_rects(rects: list[list[float]]) -> list[list[float]]:
    """Une retângulos de caracteres e palavras na mesma linha em faixas contínuas."""
    if not rects:
        return []

    # Agrupa primeiro por linha visual (usando sobreposição vertical / centro Y)
    ordered = sorted(rects, key=lambda r: (r[1] + r[3] * 0.5, r[0]))
    lines: list[list[list[float]]] = []
    for r in ordered:
        rcy = r[1] + r[3] * 0.5
        placed = False
        for grp in reversed(lines):
            g_y0 = min(x[1] for x in grp)
            g_y1 = max(x[1] + x[3] for x in grp)
            g_cy = (g_y0 + g_y1) * 0.5
            g_h = max(1.0, g_y1 - g_y0)
            if abs(rcy - g_cy) <= max(g_h, r[3]) * 0.6:
                grp.append(r)
                placed = True
                break
        if not placed:
            lines.append([r])

    # Dentro de cada linha, ordena por X e une espaços normais entre palavras
    merged: list[list[float]] = []
    for grp in lines:
        grp.sort(key=lambda r: r[0])
        cur = grp[0][:]
        for r in grp[1:]:
            gap = r[0] - (cur[0] + cur[2])
            max_gap = max(cur[3], r[3]) * 1.45
            if gap <= max_gap:
                nx0 = min(cur[0], r[0])
                ny0 = min(cur[1], r[1])
                nx1 = max(cur[0] + cur[2], r[0] + r[2])
                ny1 = max(cur[1] + cur[3], r[1] + r[3])
                cur = [nx0, ny0, nx1 - nx0, ny1 - ny0]
            else:
                merged.append(cur)
                cur = r[:]
        merged.append(cur)

    merged.sort(key=lambda r: (r[1], r[0]))
    return merged


def _char_class(ch: str) -> int:
    """Classe de caractere estilo Vim: 0=whitespace, 1=word, 2=punctuation."""
    if ch.isspace():
        return 0
    if ch.isalnum() or ch == "_":
        return 1
    return 2


class PageTextIndex:
    """Índice de texto e geometria para uma única página do PDF."""

    def __init__(self, doc: QPdfDocument, page: int) -> None:
        self.doc = doc
        self.page = page
        all_sel = doc.getAllText(page)
        self.text: str = all_sel.text() or ""
        self.length: int = len(self.text)
        self._char_rects: dict[int, list[float] | None] = {}
        self.lines: list[TextLine] = []
        if self.length > 0:
            self._build_lines()

    def _build_lines(self) -> None:
        """Agrupa índices em linhas visuais com base em quebras de linha e posição Y."""
        lines: list[TextLine] = []
        n = self.length
        i = 0
        while i < n:
            if self.text[i] in ("\r", "\n"):
                i += 1
                continue
            j = i
            while j < n and self.text[j] not in ("\r", "\n"):
                j += 1
            start = i
            end = j - 1
            # Usa os bounds da seleção para subdividir linhas longas (se necessário)
            sel = self.doc.getSelectionAtIndex(self.page, start, end - start + 1)
            bounds = sel.bounds()
            if bounds:
                rects = [r for poly in bounds if (r := _poly_to_rect(poly)) is not None]
            else:
                rects = []

            if rects:
                x0 = min(r[0] for r in rects)
                y0 = min(r[1] for r in rects)
                x1 = max(r[0] + r[2] for r in rects)
                y1 = max(r[1] + r[3] for r in rects)
            else:
                x0 = y0 = x1 = y1 = 0.0

            # Se getAllText trouxe uma linha muito alta (raro), tenta dividir por Y
            lines.append(TextLine(start=start, end=end, y_top=y0, y_bottom=y1, x_left=x0, x_right=x1))
            i = j + 1

        # Caso o PDF não use \n entre linhas (apenas coordenadas), divide por Y usando bounds
        if len(lines) <= 1 and n > 0:
            refined = self._refine_single_block_lines(0, n - 1)
            if len(refined) > 1:
                lines = refined

        self.lines = lines

    def _refine_single_block_lines(self, start: int, end: int) -> list[TextLine]:
        """Fallback: detecta quebras visuais de linha comparando Y de caracteres."""
        # Evita custo alto em páginas gigantes
        if end - start > 4000:
            return [TextLine(start, end, 0.0, 0.0, 0.0, 0.0)]
        lines: list[TextLine] = []
        cur_start = start
        prev_rect = self.char_rect(start)
        y_top = prev_rect[1] if prev_rect else 0.0
        y_bot = (prev_rect[1] + prev_rect[3]) if prev_rect else 0.0
        x_left = prev_rect[0] if prev_rect else 0.0
        x_right = (prev_rect[0] + prev_rect[2]) if prev_rect else 0.0

        for idx in range(start + 1, end + 1):
            r = self.char_rect(idx)
            if r is None:
                continue
            if prev_rect is not None:
                cy_prev = prev_rect[1] + prev_rect[3] * 0.5
                cy_cur = r[1] + r[3] * 0.5
                if abs(cy_cur - cy_prev) > max(prev_rect[3], r[3]) * 0.65:
                    lines.append(TextLine(cur_start, idx - 1, y_top, y_bot, x_left, x_right))
                    cur_start = idx
                    y_top, y_bot = r[1], r[1] + r[3]
                    x_left, x_right = r[0], r[0] + r[2]
                    prev_rect = r
                    continue
            y_top = min(y_top, r[1])
            y_bot = max(y_bot, r[1] + r[3])
            x_left = min(x_left, r[0])
            x_right = max(x_right, r[0] + r[2])
            prev_rect = r

        lines.append(TextLine(cur_start, end, y_top, y_bot, x_left, x_right))
        return lines

    def clamp_index(self, idx: int) -> int:
        if self.length == 0:
            return 0
        idx = max(0, min(self.length - 1, idx))
        # Evita estacionar em \r/\n quando possível
        if self.text[idx] in ("\r", "\n"):
            if idx > 0 and self.text[idx - 1] not in ("\r", "\n"):
                return idx - 1
            if idx + 1 < self.length and self.text[idx + 1] not in ("\r", "\n"):
                return idx + 1
        return idx

    def char_rect(self, idx: int) -> list[float] | None:
        if self.length == 0:
            return None
        idx = max(0, min(self.length - 1, idx))
        if idx in self._char_rects:
            return self._char_rects[idx]
        sel = self.doc.getSelectionAtIndex(self.page, idx, 1)
        rect: list[float] | None = None
        bounds = sel.bounds()
        if bounds:
            for poly in bounds:
                r = _poly_to_rect(poly)
                if r is not None:
                    rect = r
                    break
        if rect is None:
            br = sel.boundingRectangle()
            if br.width() > 0.05 or br.height() > 0.05:
                rect = [float(br.x()), float(br.y()), max(float(br.width()), 1.0), max(float(br.height()), 1.0)]
        self._char_rects[idx] = rect
        return rect

    def line_index_for(self, idx: int) -> int:
        if not self.lines:
            return 0
        for li, line in enumerate(self.lines):
            if line.start <= idx <= line.end:
                return li
            if idx < line.start:
                return max(0, li - 1)
        return len(self.lines) - 1

    def first_visible_index(self, top_y: float) -> int:
        """Retorna o primeiro índice visível abaixo ou na altura top_y."""
        if not self.lines:
            return 0
        for line in self.lines:
            if line.y_bottom >= top_y - 2.0:
                return self.line_first_nonblank(line.start)
        return self.lines[0].start

    # ── Movimentos Vim ──────────────────────────────────────────────

    def next_char(self, idx: int, count: int = 1) -> int:
        if self.length == 0:
            return 0
        cur = idx
        for _ in range(max(1, count)):
            nxt = cur + 1
            while nxt < self.length and self.text[nxt] in ("\r", "\n"):
                nxt += 1
            if nxt >= self.length:
                break
            cur = nxt
        return cur

    def prev_char(self, idx: int, count: int = 1) -> int:
        if self.length == 0:
            return 0
        cur = idx
        for _ in range(max(1, count)):
            prv = cur - 1
            while prv >= 0 and self.text[prv] in ("\r", "\n"):
                prv -= 1
            if prv < 0:
                break
            cur = prv
        return cur

    def line_start(self, idx: int) -> int:
        if not self.lines:
            return 0
        return self.lines[self.line_index_for(idx)].start

    def line_first_nonblank(self, idx: int) -> int:
        if not self.lines:
            return 0
        line = self.lines[self.line_index_for(idx)]
        i = line.start
        while i < line.end and self.text[i].isspace():
            i += 1
        return i

    def line_end(self, idx: int) -> int:
        if not self.lines:
            return 0
        return self.lines[self.line_index_for(idx)].end

    def line_move(self, idx: int, delta: int) -> int:
        """Move verticalmente preservando a coordenada X mais próxima."""
        if not self.lines:
            return 0
        cur_li = self.line_index_for(idx)
        target_li = max(0, min(len(self.lines) - 1, cur_li + delta))
        if target_li == cur_li:
            return idx

        cur_rect = self.char_rect(idx)
        target_x = (cur_rect[0] + cur_rect[2] * 0.5) if cur_rect else None
        col_offset = idx - self.lines[cur_li].start
        tline = self.lines[target_li]

        if target_x is None:
            return min(tline.end, tline.start + max(0, col_offset))

        # Busca binária aproximada pelo X mais próximo (funciona em linhas proporcionais)
        lo, hi = tline.start, tline.end
        best = lo
        best_dist = float("inf")
        # Para linhas curtas, faz varredura direta; para longas, busca binária + vizinhos
        if hi - lo <= 160:
            candidates = range(lo, hi + 1)
        else:
            l, r = lo, hi
            while r - l > 12:
                mid = (l + r) // 2
                mr = self.char_rect(mid)
                if mr is None:
                    break
                if mr[0] + mr[2] * 0.5 < target_x:
                    l = mid
                else:
                    r = mid
            candidates = range(max(lo, l - 4), min(hi, r + 4) + 1)

        for ci in candidates:
            if self.text[ci] in ("\r", "\n"):
                continue
            cr = self.char_rect(ci)
            if cr is None:
                continue
            dist = abs((cr[0] + cr[2] * 0.5) - target_x)
            if dist < best_dist:
                best_dist = dist
                best = ci
        return best

    def next_word(self, idx: int, count: int = 1) -> int:
        if self.length == 0:
            return 0
        cur = max(0, min(self.length - 1, idx))
        n = self.length
        for _ in range(max(1, count)):
            cls = _char_class(self.text[cur])
            i = cur
            if cls != 0:
                while i < n and _char_class(self.text[i]) == cls:
                    i += 1
            while i < n and _char_class(self.text[i]) == 0:
                i += 1
            if i >= n:
                cur = self.clamp_index(n - 1)
                break
            cur = i
        return cur

    def prev_word(self, idx: int, count: int = 1) -> int:
        if self.length == 0:
            return 0
        cur = max(0, min(self.length - 1, idx))
        for _ in range(max(1, count)):
            i = cur - 1
            while i >= 0 and _char_class(self.text[i]) == 0:
                i -= 1
            if i < 0:
                cur = 0
                break
            cls = _char_class(self.text[i])
            while i - 1 >= 0 and _char_class(self.text[i - 1]) == cls:
                i -= 1
            cur = i
        return cur

    def word_end(self, idx: int, count: int = 1) -> int:
        if self.length == 0:
            return 0
        cur = max(0, min(self.length - 1, idx))
        n = self.length
        for _ in range(max(1, count)):
            i = cur + 1
            while i < n and _char_class(self.text[i]) == 0:
                i += 1
            if i >= n:
                cur = self.clamp_index(n - 1)
                break
            cls = _char_class(self.text[i])
            while i + 1 < n and _char_class(self.text[i + 1]) == cls:
                i += 1
            cur = i
        return cur

    def inner_word(self, idx: int) -> tuple[int, int]:
        if self.length == 0:
            return (0, 0)
        cur = max(0, min(self.length - 1, idx))
        cls = _char_class(self.text[cur])
        lo = hi = cur
        while lo - 1 >= 0 and _char_class(self.text[lo - 1]) == cls:
            lo -= 1
        while hi + 1 < self.length and _char_class(self.text[hi + 1]) == cls:
            hi += 1
        return (lo, hi)

    def inner_line(self, idx: int) -> tuple[int, int]:
        if not self.lines:
            return (0, max(0, self.length - 1))
        line = self.lines[self.line_index_for(idx)]
        return (line.start, line.end)

    def doc_start(self) -> int:
        return self.lines[0].start if self.lines else 0

    def doc_end(self) -> int:
        return self.lines[-1].end if self.lines else max(0, self.length - 1)

    def find_char_forward(self, idx: int, ch: str, count: int = 1) -> int:
        cur = idx
        found = 0
        for i in range(idx + 1, self.length):
            if self.text[i] == ch:
                found += 1
                cur = i
                if found >= count:
                    break
        return cur

    def find_char_backward(self, idx: int, ch: str, count: int = 1) -> int:
        cur = idx
        found = 0
        for i in range(idx - 1, -1, -1):
            if self.text[i] == ch:
                found += 1
                cur = i
                if found >= count:
                    break
        return cur

    def hit_test(self, x: float, y: float) -> int | None:
        """Retorna o índice de caractere mais próximo do ponto (x, y) em pts PDF."""
        if not self.lines or self.length == 0:
            return None

        # 1) Encontra a linha mais próxima verticalmente
        best_line = self.lines[0]
        best_dy = float("inf")
        for line in self.lines:
            if line.y_top <= y <= line.y_bottom:
                dy = 0.0
            else:
                dy = min(abs(y - line.y_top), abs(y - line.y_bottom))
            if dy < best_dy:
                best_dy = dy
                best_line = line

        if best_dy > 48.0:
            return None

        # 2) Dentro da linha, acha o caractere mais próximo em X
        best_idx = best_line.start
        best_dx = float("inf")
        for idx in range(best_line.start, best_line.end + 1):
            if self.text[idx] in ("\r", "\n"):
                continue
            r = self.char_rect(idx)
            if r is None:
                continue
            if r[0] <= x <= r[0] + r[2]:
                return idx
            dist = abs((r[0] + r[2] * 0.5) - x)
            if dist < best_dx:
                best_dx = dist
                best_idx = idx
        return best_idx

    def selection_data(
        self, anchor: int, cursor: int, line_mode: bool = False
    ) -> tuple[str, int, int, list[list[float]]]:
        """Calcula texto e retângulos mesclados de uma seleção entre anchor e cursor."""
        if self.length == 0:
            return ("", 0, 0, [])

        a = max(0, min(self.length - 1, anchor))
        b = max(0, min(self.length - 1, cursor))
        start, end = (a, b) if a <= b else (b, a)

        if line_mode and self.lines:
            l1 = self.line_index_for(start)
            l2 = self.line_index_for(end)
            start = self.lines[l1].start
            end = self.lines[l2].end

        length = end - start + 1
        sel = self.doc.getSelectionAtIndex(self.page, start, length)
        text = sel.text() or self.text[start : end + 1]
        raw_rects = [
            r for poly in (sel.bounds() or []) if (r := _poly_to_rect(poly)) is not None
        ]
        if not raw_rects:
            br = sel.boundingRectangle()
            if br.width() > 0.05 or br.height() > 0.05:
                raw_rects = [[float(br.x()), float(br.y()), float(br.width()), float(br.height())]]
        merged = _merge_line_rects(raw_rects)
        return (text, start, end, merged)
