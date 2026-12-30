"""Persistência em JSON (por SHA-256 ou sidecar), importação e exportação Markdown."""

from __future__ import annotations

from pathlib import Path
import hashlib
import json

from .config import DATA_DIR, HIGHLIGHT_COLOR_LABELS
from .models import DocumentState


def compute_sha256(file_path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def sidecar_path_for(pdf_path: str | Path, sha256: str, beside_pdf: bool = False) -> Path:
    p = Path(pdf_path).resolve()
    if beside_pdf:
        return p.with_suffix(p.suffix + ".zathvim.json")
    return DATA_DIR / "documents" / f"{sha256}.json"


def load_document_state(pdf_path: str | Path, beside_pdf: bool = False) -> DocumentState:
    p = Path(pdf_path).resolve()
    sha = compute_sha256(p)

    # Tenta sidecar ao lado do PDF primeiro se existir, senão usa DATA_DIR
    candidates = [
        sidecar_path_for(p, sha, beside_pdf=True),
        sidecar_path_for(p, sha, beside_pdf=False),
    ]
    if not beside_pdf:
        candidates.reverse()

    for cand in candidates:
        if cand.exists():
            try:
                raw = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    state = DocumentState.from_dict(raw)
                    state.pdf_path = str(p)
                    state.pdf_sha256 = sha
                    return state
            except (OSError, json.JSONDecodeError):
                continue

    return DocumentState(pdf_path=str(p), pdf_sha256=sha)


def save_document_state(
    state: DocumentState,
    beside_pdf: bool = False,
    target_path: str | Path | None = None,
) -> Path:
    if target_path is not None:
        out = Path(target_path).expanduser().resolve()
    else:
        if not state.pdf_sha256 and state.pdf_path:
            state.pdf_sha256 = compute_sha256(state.pdf_path)
        out = sidecar_path_for(state.pdf_path, state.pdf_sha256, beside_pdf=beside_pdf)

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_text(json.dumps(state.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(out)
    return out


def import_state_json(json_path: str | Path, current_state: DocumentState) -> tuple[int, int]:
    """Mescla highlights e comentários de um arquivo JSON no estado atual."""
    p = Path(json_path).expanduser().resolve()
    raw = json.loads(p.read_text(encoding="utf-8"))
    imported = DocumentState.from_dict(raw)

    existing_hl_ids = {h.id for h in current_state.highlights}
    existing_pc_ids = {c.id for c in current_state.page_comments}

    added_hl = 0
    for h in imported.highlights:
        if h.id not in existing_hl_ids:
            current_state.highlights.append(h)
            added_hl += 1

    added_pc = 0
    for c in imported.page_comments:
        if c.id not in existing_pc_ids:
            current_state.page_comments.append(c)
            added_pc += 1

    return added_hl, added_pc


def export_markdown(state: DocumentState, out_path: str | Path, doc_title: str = "") -> Path:
    """Exporta todas as anotações (highlights, comentários por seleção e por página) em Markdown."""
    p = Path(out_path).expanduser().resolve()
    title = doc_title or (Path(state.pdf_path).stem if state.pdf_path else "Documento")

    lines: list[str] = [
        f"# Notas — {title}",
        "",
        f"- **Arquivo:** `{state.pdf_path}`",
        f"- **Highlights:** {sum(1 for h in state.highlights if not h.is_commented)}",
        f"- **Comentários por seleção:** {sum(1 for h in state.highlights if h.is_commented)}",
        f"- **Comentários por página:** {len(state.page_comments)}",
        "",
        "---",
        "",
    ]

    pages = sorted(
        {h.page for h in state.highlights} | {c.page for c in state.page_comments}
    )

    if not pages:
        lines.append("_Nenhuma anotação registrada ainda._")
    else:
        for page in pages:
            lines.append(f"## Página {page + 1}")
            lines.append("")

            pcs = state.page_comments_on_page(page)
            if pcs:
                lines.append("### Comentários da página")
                lines.append("")
                for pc in pcs:
                    body = pc.text.strip().replace("\n", "\n  ")
                    lines.append(f"- 📝 {body}")
                lines.append("")

            hls = state.highlights_on_page(page)
            if hls:
                lines.append("### Destaques e comentários por seleção")
                lines.append("")
                for hl in hls:
                    color_label = HIGHLIGHT_COLOR_LABELS.get(hl.color.lower(), hl.color)
                    quoted = " ".join(hl.text.split())
                    lines.append(f"> {quoted}")
                    lines.append(f"")
                    if hl.is_commented:
                        lines.append(f"**Comentário ({color_label}):** {hl.comment.strip()}")
                    else:
                        lines.append(f"*Highlight ({color_label})*")
                    lines.append("")

            lines.append("---")
            lines.append("")

    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return p
