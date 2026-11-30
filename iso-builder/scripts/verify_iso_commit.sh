#!/usr/bin/env bash
# ==============================================================================
# Reims Desktop: verifica o stamp REIMS_COMMIT de uma ISO (ou de uma árvore de
# ISO já extraída) contra o commit esperado.
#
# Uso:
#   verify_iso_commit.sh <iso-file | iso-root-dir> [--expect <commit>]
#
#   <iso-file>      Imagem .iso; o stamp é extraído de /.disk/reims-commit
#                   (requer xorriso).
#   <iso-root-dir>  Diretório da ISO já extraído (contém .disk/reims-commit).
#   --expect        Commit esperado (padrão: HEAD do repositório atual).
#
# Exit 0 quando o commit da ISO corresponde ao esperado; 1 caso contrário.
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

TARGET=""
EXPECTED=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --expect)
            EXPECTED="${2:-}"
            shift 2
            ;;
        *)
            TARGET="$1"
            shift
            ;;
    esac
done

die() { echo "ERRO: $*" >&2; exit 1; }

[[ -n "${TARGET}" ]] || die "uso: verify_iso_commit.sh <iso-file|iso-root-dir> [--expect <commit>]"
[[ -e "${TARGET}" ]] || die "alvo não encontrado: ${TARGET}"

if [[ -z "${EXPECTED}" ]]; then
    EXPECTED="$(git -C "${REPO_ROOT}" rev-parse --short=12 HEAD 2>/dev/null || true)"
    [[ -n "${EXPECTED}" ]] || die "não foi possível determinar o commit esperado (use --expect)"
fi

STAMP_CONTENT=""
if [[ -d "${TARGET}" ]]; then
    STAMP_FILE="${TARGET}/.disk/reims-commit"
    [[ -f "${STAMP_FILE}" ]] || die "stamp ${STAMP_FILE} não encontrado"
    STAMP_CONTENT="$(cat "${STAMP_FILE}")"
elif [[ -f "${TARGET}" ]]; then
    command -v xorriso >/dev/null 2>&1 || die "xorriso necessário para ler a ISO"
    tmp="$(mktemp -d)"
    trap 'rm -rf "${tmp}"' EXIT
    if ! xorriso -osirrox on -indev "${TARGET}" -extract /.disk/reims-commit "${tmp}/reims-commit" >/dev/null 2>&1; then
        die "stamp /.disk/reims-commit ausente na ISO ${TARGET}"
    fi
    [[ -f "${tmp}/reims-commit" ]] || die "stamp /.disk/reims-commit ausente na ISO ${TARGET}"
    STAMP_CONTENT="$(cat "${tmp}/reims-commit")"
else
    die "alvo inválido: ${TARGET}"
fi

ISO_COMMIT="$(printf '%s\n' "${STAMP_CONTENT}" | sed -n 's/^REIMS_COMMIT=//p' | head -n1)"
[[ -n "${ISO_COMMIT}" ]] || die "REIMS_COMMIT ausente no stamp"

echo "ISO commit : ${ISO_COMMIT}"
echo "Esperado   : ${EXPECTED}"

if [[ "${ISO_COMMIT}" != "${EXPECTED}" ]]; then
    echo "ERRO: commit da ISO (${ISO_COMMIT}) difere do esperado (${EXPECTED})." >&2
    exit 1
fi

echo "✓ ISO produzida a partir do commit esperado."
