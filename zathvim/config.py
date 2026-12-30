"""Configurações, opções (:set) e paleta de cores do ZathVim."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any
import json


DATA_DIR = Path.home() / ".local" / "share" / "zathvim"
CONFIG_FILE = Path.home() / ".config" / "zathvim" / "config.json"


# Paleta de cores para highlights e comentários (nome -> hex RGB)
HIGHLIGHT_COLORS: dict[str, str] = {
    "yellow": "#F7D94C",
    "green": "#6EE78A",
    "blue": "#6CC4F5",
    "pink": "#F58FB1",
    "orange": "#F7A55B",
    "purple": "#C397F5",
}

HIGHLIGHT_COLOR_ORDER = ["yellow", "green", "blue", "pink", "orange", "purple"]

HIGHLIGHT_COLOR_LABELS: dict[str, str] = {
    "yellow": "Amarelo",
    "green": "Verde",
    "blue": "Azul",
    "pink": "Rosa",
    "orange": "Laranja",
    "purple": "Roxo",
}


def resolve_color(name_or_hex: str) -> str:
    """Resolve um nome de cor conhecido ou retorna o hex se válido."""
    key = (name_or_hex or "").strip().lower()
    if key in HIGHLIGHT_COLORS:
        return HIGHLIGHT_COLORS[key]
    if key.startswith("#") and len(key) in (4, 7):
        return key.upper()
    return HIGHLIGHT_COLORS["yellow"]


@dataclass
class Settings:
    """Opções configuráveis via :set <opção> [valor]."""

    # Visualização estilo Zathura
    recolor: bool = False
    recolor_darkcolor: str = "#ECEFF4"
    recolor_lightcolor: str = "#1E222A"
    recolor_keephue: bool = True

    dual_page: bool = False
    first_page_column: int = 1  # 1 ou 2 (para capa isolada no modo 2 páginas)
    page_padding: int = 14
    continuous: bool = True
    render_scale_cap: float = 4.0

    # Navegação / Zoom
    scroll_step: int = 72
    scroll_hstep: int = 56
    zoom_step: float = 0.12
    zoom_min: float = 0.25
    zoom_max: float = 5.0
    default_adjust: str = "width"  # "best-fit", "width", "manual"

    # Interface
    show_statusbar: bool = True
    show_inputbar: bool = True
    show_annotations: bool = True
    show_page_comment_badge: bool = True
    show_page_numbers: bool = True

    # Anotações
    highlight_color: str = "yellow"
    highlight_opacity: float = 0.36
    auto_save: bool = True
    sidecar_beside_pdf: bool = False  # se True, salva <pdf>.zathvim.json junto ao PDF

    # Background do viewport
    default_bg: str = "#14171D"

    # Atalhos customizados via :map <tecla> <comando>
    custom_maps: dict[str, str] = field(default_factory=dict)

    # Histórico de comandos/pesquisa
    recent_files: list[str] = field(default_factory=list)

    def set_option(self, name: str, raw_value: str | None = None) -> tuple[bool, str]:
        """Aplica uma opção ao estilo :set do Zathura/Vim."""
        key = name.strip().lower().replace("-", "_")
        aliases = {
            "adjust_open": "default_adjust",
            "recolor_dark": "recolor_darkcolor",
            "recolor_light": "recolor_lightcolor",
            "hl_color": "highlight_color",
            "bg": "default_bg",
            "pages_per_row": "dual_page",
        }
        key = aliases.get(key, key)

        if key == "dual_page" and raw_value in ("1", "2"):
            self.dual_page = raw_value == "2"
            return True, f"dual-page = {self.dual_page}"

        if key == "guioptions" and raw_value is not None:
            self.show_statusbar = "s" in raw_value
            self.show_inputbar = "c" in raw_value or "s" in raw_value
            return True, f"guioptions = {raw_value}"

        if not hasattr(self, key) or key in ("custom_maps", "recent_files"):
            return False, f"Opção desconhecida: {name}"

        current = getattr(self, key)

        if isinstance(current, bool):
            if raw_value is None or raw_value == "":
                new_val = not current
            elif raw_value.lower() in ("true", "1", "yes", "on", "sim"):
                new_val = True
            elif raw_value.lower() in ("false", "0", "no", "off", "nao", "não"):
                new_val = False
            else:
                return False, f"Valor booleano inválido para {name}: {raw_value}"
            setattr(self, key, new_val)
            return True, f"{name} = {'true' if new_val else 'false'}"

        if raw_value is None or raw_value == "":
            return True, f"{name} = {current}"

        if isinstance(current, int):
            try:
                val = int(raw_value)
            except ValueError:
                return False, f"Valor inteiro inválido para {name}: {raw_value}"
            if key == "first_page_column":
                val = 1 if val <= 1 else 2
            elif key == "page_padding":
                val = max(0, min(80, val))
            elif key in ("scroll_step", "scroll_hstep"):
                val = max(10, min(600, val))
            setattr(self, key, val)
            return True, f"{name} = {val}"

        if isinstance(current, float):
            try:
                val = float(raw_value)
            except ValueError:
                return False, f"Valor numérico inválido para {name}: {raw_value}"
            if key == "highlight_opacity":
                val = max(0.08, min(0.85, val))
            elif key == "zoom_step":
                val = max(0.02, min(1.0, val))
            setattr(self, key, val)
            return True, f"{name} = {val:.2f}"

        if key == "highlight_color":
            val = raw_value.strip().lower()
            if val not in HIGHLIGHT_COLORS and not (val.startswith("#") and len(val) in (4, 7)):
                return False, (
                    f"Cor inválida: {raw_value}. Use: {', '.join(HIGHLIGHT_COLOR_ORDER)} ou #RRGGBB"
                )
            setattr(self, key, val)
            return True, f"{name} = {val}"

        if key == "default_adjust":
            val = raw_value.strip().lower()
            if val not in ("best-fit", "width", "manual"):
                return False, "Use: best-fit, width ou manual"
            setattr(self, key, val)
            return True, f"{name} = {val}"

        setattr(self, key, raw_value.strip())
        return True, f"{name} = {raw_value.strip()}"

    def add_recent_file(self, path: str) -> None:
        resolved = str(Path(path).resolve())
        self.recent_files = [p for p in self.recent_files if p != resolved]
        self.recent_files.insert(0, resolved)
        self.recent_files = self.recent_files[:25]

    def save(self, path: Path = CONFIG_FILE) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            data = asdict(self)
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    @classmethod
    def load(cls, path: Path = CONFIG_FILE) -> "Settings":
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return cls()
            s = cls()
            valid_fields = set(asdict(s).keys())
            for k, v in raw.items():
                if k in valid_fields:
                    setattr(s, k, v)
            return s
        except (OSError, json.JSONDecodeError):
            return cls()
