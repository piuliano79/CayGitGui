#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Paolo Iuliano
# Install cayGitGui for the current user: app menu entry, icon, and a
# "caygitgui" command. No root needed.  Usage:
#   ./install.sh              install (or update after changes)
#   ./install.sh --uninstall  remove everything it installed
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
BIN="$HOME/.local/bin"
APPDIR="$DATA/caygitgui"
LAUNCHER="$BIN/caygitgui"
DESKTOP="$DATA/applications/caygitgui.desktop"
SIZES="16 24 32 48 64 128 256"

refresh_caches() {
    command -v update-desktop-database >/dev/null && update-desktop-database -q "$DATA/applications" 2>/dev/null || true
    command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t "$DATA/icons/hicolor" 2>/dev/null || true
}

if [ "${1:-}" = "--uninstall" ]; then
    rm -rf "$APPDIR" "$LAUNCHER" "$DESKTOP"
    for s in $SIZES; do rm -f "$DATA/icons/hicolor/${s}x${s}/apps/caygitgui.png"; done
    refresh_caches
    echo "cayGitGui removed. (Your settings are kept in ~/.config/cayGitGui)"
    exit 0
fi

command -v git >/dev/null || { echo "Error: git is not installed (sudo apt install git)"; exit 1; }
python3 -c "import PyQt6.QtWidgets" 2>/dev/null || {
    echo "Error: PyQt6 is not installed (sudo apt install python3-pyqt6, or pip install -r requirements.txt)"; exit 1; }

# 1. copy the program
rm -rf "$APPDIR"
mkdir -p "$APPDIR" "$BIN" "$DATA/applications"
cp -r "$SRC/caygitgui" "$APPDIR/"
cp "$SRC/LICENSE" "$APPDIR/"
find "$APPDIR" -name __pycache__ -prune -exec rm -rf {} +

# 2. the command
cat > "$LAUNCHER" <<EOF
#!/bin/sh
export PYTHONPATH="$APPDIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m caygitgui "\$@"
EOF
chmod +x "$LAUNCHER"

# 3. icons, drawn by the app itself at every size
QT_QPA_PLATFORM=offscreen PYTHONPATH="$APPDIR" python3 - "$DATA/icons/hicolor" $SIZES <<'EOF' 2>/dev/null
import os, sys
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from caygitgui.ui.icons import app_pixmap
root = sys.argv[1]
for s in map(int, sys.argv[2:]):
    d = os.path.join(root, f"{s}x{s}", "apps")
    os.makedirs(d, exist_ok=True)
    app_pixmap(s).save(os.path.join(d, "caygitgui.png"))
EOF

# 4. the app menu entry (this is what you pin to the panel / dock)
cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=cayGitGui
GenericName=Git client
Comment=Graphical Git client
Comment[it]=Client Git grafico
Comment[fr]=Client Git graphique
Comment[es]=Cliente Git gráfico
Comment[de]=Grafischer Git-Client
Exec=$LAUNCHER %F
Icon=caygitgui
Terminal=false
Categories=Development;RevisionControl;
Keywords=git;vcs;version;commit;branch;
StartupWMClass=caygitgui
StartupNotify=true
EOF
chmod +x "$DESKTOP"
refresh_caches

echo "cayGitGui installed."
echo "  Application menu: search for \"cayGitGui\", then right-click → Add to favorites / panel"
echo "  From a terminal:  $LAUNCHER"
