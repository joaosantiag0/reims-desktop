#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ARGS=("$@")

echo "=================================================="
echo " Reims Desktop: Debian Package Compilation (.deb) "
echo "=================================================="

# Cada script sobrescreve só o próprio .deb; .debs de builds anteriores (outra
# versão/commit) ficam em dist/ e acabavam anexados à Release pelos globs
# dist/reims-*_*.deb. Limpa antes de compilar.
DIST_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)/dist"
if compgen -G "${DIST_DIR}/reims-*.deb" >/dev/null; then
    rm -f "${DIST_DIR}"/reims-*.deb
fi

"${SCRIPT_DIR}/build_core_deb.sh"
"${SCRIPT_DIR}/build_gui_deb.sh"
"${SCRIPT_DIR}/build_web_deb.sh"
"${SCRIPT_DIR}/build_reims_binaries.sh" "${ARGS[@]:-}"

echo ""
echo "All packages successfully generated in dist/:"
ls -lh "${SCRIPT_DIR}/../../dist"/*.deb
