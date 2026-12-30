#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/zathvim/app"
BIN_DIR="$HOME/.local/bin"
BIN_FILE="$BIN_DIR/zathvim"
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP_FILE="$DESKTOP_DIR/zathvim.desktop"
PYTHON_BIN="$(command -v python3)"

# Prefere /usr/bin/python3 para não depender de venv ativo ao abrir de qualquer terminal
if [[ -x /usr/bin/python3 ]]; then
  PYTHON_BIN="/usr/bin/python3"
fi

if [[ "${1:-}" == "--uninstall" ]]; then
  rm -f "$BIN_FILE" "$DESKTOP_FILE"
  rm -rf "$APP_DIR"
  echo "ZathVim desinstalado com sucesso."
  exit 0
fi

mkdir -p "$APP_DIR" "$BIN_DIR" "$DESKTOP_DIR"

# Copia o pacote (remove versão antiga limpa)
rm -rf "$APP_DIR/zathvim"
cp -r "$SCRIPT_DIR/zathvim" "$APP_DIR/zathvim"
cp "$SCRIPT_DIR/zathvim.py" "$APP_DIR/zathvim_launcher.py"
find "$APP_DIR" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

# Cria wrapper executável global em ~/.local/bin/zathvim
cat > "$BIN_FILE" <<EOF
#!/usr/bin/env bash
exec "$PYTHON_BIN" "$APP_DIR/zathvim_launcher.py" "\$@"
EOF
chmod +x "$BIN_FILE" "$APP_DIR/zathvim_launcher.py"

# Cria entrada .desktop para integração com o ambiente gráfico
cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=ZathVim
GenericName=Leitor de PDF
Comment=Leitor de PDF estilo Zathura com ideologia Vim, highlights e comentários
Exec=$BIN_FILE %f
Terminal=false
Categories=Office;Viewer;Utility;
MimeType=application/pdf;
StartupNotify=true
EOF

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$DESKTOP_DIR" >/dev/null 2>&1 || true
fi

echo "ZathVim instalado com sucesso!"
echo "  Comando:  $BIN_FILE"
echo "  App dir:  $APP_DIR"
echo "  Desktop:  $DESKTOP_FILE"
echo ""
echo "Uso: zathvim arquivo.pdf"
echo "Para desinstalar: ./install.sh --uninstall"
