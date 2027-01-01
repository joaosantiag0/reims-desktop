#!/usr/bin/env bash
set -euo pipefail

# Diretórios base
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DIST_DIR="${REPO_ROOT}/dist"
STAGE_DIR="${REPO_ROOT}/build/stage-reims-web"

# Versão do pacote: sobrescreva com REIMS_VERSION (ex.: 0.1.0+build.20261124)
REIMS_VERSION="${REIMS_VERSION:-0.1.0}"

echo "==> Iniciando empacotamento do reims-web..."

FRONTEND_DIR="${REPO_ROOT}/reims-web/frontend"
STATIC_DIR="${REPO_ROOT}/reims-web/src/reims_web/static"

# Reconstrói o bundle React antes de empacotar, para que o .deb nunca leve um
# static/assets/* desatualizado em relação ao código-fonte do frontend.
# Pode ser desativado com REIMS_SKIP_FRONTEND_BUILD=1 (ex.: ambientes offline
# que já fornecem o bundle commitado).
if [[ "${REIMS_SKIP_FRONTEND_BUILD:-0}" != "1" ]]; then
    if ! command -v npm >/dev/null 2>&1; then
        echo "AVISO: npm não encontrado; usando o bundle commitado em ${STATIC_DIR}." >&2
    elif [[ ! -f "${FRONTEND_DIR}/package.json" ]]; then
        echo "AVISO: ${FRONTEND_DIR}/package.json não encontrado; usando bundle commitado." >&2
    else
        echo "==> Reconstruindo frontend React (npm ci && npm run build)..."
        if [[ -f "${FRONTEND_DIR}/package-lock.json" ]]; then
            ( cd "${FRONTEND_DIR}" && npm ci --no-audit --no-fund )
        else
            ( cd "${FRONTEND_DIR}" && npm install --no-audit --no-fund )
        fi
        ( cd "${FRONTEND_DIR}" && npm run build )
        # Registra o fingerprint das fontes que geraram o bundle empacotado,
        # usado pelo teste que detecta bundle desatualizado.
        python3 "${REPO_ROOT}/scripts/frontend_bundle.py" write
    fi
fi

# Limpeza e preparação
rm -rf "${STAGE_DIR}"
mkdir -p "${STAGE_DIR}" "${DIST_DIR}"

# Copia template do pacote (inclui DEBIAN/, usr/bin, lib/systemd)
cp -R "${REPO_ROOT}/packaging/templates/reims-web/." "${STAGE_DIR}/"

# Instala o código Python do reims_web em dist-packages do pacote
PYTHON_DEST="${STAGE_DIR}/usr/lib/python3/dist-packages/reims_web"
mkdir -p "${PYTHON_DEST}"
cp -R "${REPO_ROOT}/reims-web/src/reims_web/." "${PYTHON_DEST}/"
# Stamp the packaged __version__ so the web app reports the built version.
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
# Bytecode caches from local test runs are not part of the package.
find "${PYTHON_DEST}" -type d -name "__pycache__" -prune -exec rm -rf {} +
find "${PYTHON_DEST}" -type f \( -name "*.pyc" -o -name "*.pyo" \) -delete

# Garante permissões de execução nos scripts
chmod 755 "${STAGE_DIR}/DEBIAN"
chmod 755 "${STAGE_DIR}/DEBIAN/postinst"
chmod 755 "${STAGE_DIR}/usr/bin/"*
chmod 644 "${STAGE_DIR}/lib/systemd/system/reims-web.service"

# Aplica a versão no control e gera o pacote
sed -i.bak "s/^Version: .*/Version: ${REIMS_VERSION}/" "${STAGE_DIR}/DEBIAN/control"
rm -f "${STAGE_DIR}/DEBIAN/control.bak"

OUTPUT_DEB="${DIST_DIR}/reims-web_${REIMS_VERSION}_all.deb"
python3 "${SCRIPT_DIR}/make_deb.py" "${STAGE_DIR}" "${OUTPUT_DEB}"

echo "==> Pacote reims-web gerado com sucesso em: ${OUTPUT_DEB}"
