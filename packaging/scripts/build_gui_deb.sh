#!/usr/bin/env bash
set -euo pipefail

# Diretórios base
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DIST_DIR="${REPO_ROOT}/dist"
STAGE_DIR="${REPO_ROOT}/build/stage-reims-gui"

# Versão do pacote: sobrescreva com REIMS_VERSION (ex.: 0.1.0+build.20261124)
REIMS_VERSION="${REIMS_VERSION:-0.1.0}"

echo "==> Iniciando empacotamento do reims-gui..."

# Limpeza e preparação
rm -rf "${STAGE_DIR}"
mkdir -p "${STAGE_DIR}" "${DIST_DIR}"

# Copia template do pacote
cp -R "${REPO_ROOT}/packaging/templates/reims-gui/." "${STAGE_DIR}/"

# Instala o código Python do reims_gui em dist-packages do pacote
PYTHON_DEST="${STAGE_DIR}/usr/lib/python3/dist-packages/reims_gui"
mkdir -p "${PYTHON_DEST}"
cp -R "${REPO_ROOT}/reims-gui/src/reims_gui/." "${PYTHON_DEST}/"
# Stamp the packaged __version__ so the runtime fallback matches DEBIAN/control.
REIMS_VERSION="${REIMS_VERSION}" INIT_FILE="${PYTHON_DEST}/__init__.py" python3 - <<'PY'
import os
import re
from pathlib import Path

init_path = Path(os.environ["INIT_FILE"])
version = os.environ["REIMS_VERSION"]
text = init_path.read_text(encoding="utf-8")
updated, count = re.subn(
    r'^__version__\s*=\s*["\'][^"\']*["\']',
    f'__version__ = "{version}"',
    text,
    flags=re.MULTILINE,
)
if count == 0:
    updated = text.rstrip() + f'\n\n__version__ = "{version}"\n'
init_path.write_text(updated, encoding="utf-8")
PY
# Bytecode caches from the dev venv are not part of the package.
find "${PYTHON_DEST}" -type d -name "__pycache__" -prune -exec rm -rf {} +
find "${PYTHON_DEST}" -type f \( -name "*.pyc" -o -name "*.pyo" \) -delete

# Garante permissões de execução nos scripts
chmod 755 "${STAGE_DIR}/DEBIAN"
chmod 755 "${STAGE_DIR}/DEBIAN/postinst"
chmod 755 "${STAGE_DIR}/usr/bin/"*

# Permissões nos arquivos estáticos
chmod 644 "${STAGE_DIR}/usr/share/applications/"*.desktop
if [[ -d "${STAGE_DIR}/etc/xdg/autostart" ]]; then
    chmod 644 "${STAGE_DIR}/etc/xdg/autostart/"*.desktop
fi
find "${STAGE_DIR}/usr/share/icons" -type f -exec chmod 644 {} +
find "${STAGE_DIR}/usr/share/pixmaps" -type f -exec chmod 644 {} +

# Aplica a versão no control e gera o pacote
sed -i.bak "s/^Version: .*/Version: ${REIMS_VERSION}/" "${STAGE_DIR}/DEBIAN/control"
rm -f "${STAGE_DIR}/DEBIAN/control.bak"

OUTPUT_DEB="${DIST_DIR}/reims-gui_${REIMS_VERSION}_all.deb"
python3 "${SCRIPT_DIR}/make_deb.py" "${STAGE_DIR}" "${OUTPUT_DEB}"

echo "==> Pacote reims-gui gerado com sucesso em: ${OUTPUT_DEB}"
