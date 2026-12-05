#!/usr/bin/env bash
# ==============================================================================
# Publica uma ISO grande (ex.: o remaster do Lubuntu, ~2,7 GiB) no site de
# downloads, sem passar pelo limite de 2 GiB por asset do GitHub Releases.
#
# Uso: publish-local-iso.sh <arquivo.iso> <versao> [flavor] [rotulo]
#   arquivo  ISO já enviado para a VPS (pode estar em isos/.incoming/)
#   versao   ex.: v0.3.0 ou dev-8b0334b
#   flavor   minimal | lubuntu (padrão: inferido do nome do arquivo)
#   rotulo   nome exibido (padrão: "Reims Desktop <versao>")
#
# O arquivo é movido para <destino>/<base>-<versao>.iso, com .sha256 e .meta,
# e as versões anteriores do mesmo flavor (source=local) são removidas.
# No fim chama render-iso-site.sh.
#
# Requer: sha256sum, jq e render-iso-site.sh ao lado deste script.
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="${REIMS_ISO_DIR:-${SCRIPT_DIR}}"

usage() { echo "uso: publish-local-iso.sh <arquivo.iso> <versao> [flavor] [rotulo]" >&2; exit 2; }
INPUT="${1:-}"; VERSION="${2:-}"
[[ -n "${INPUT}" && -n "${VERSION}" ]] || usage
FLAVOR="${3:-}"
LABEL="${4:-}"

[[ -f "${INPUT}" ]] || { echo "ERRO: arquivo não encontrado: ${INPUT}" >&2; exit 1; }
VERSION="${VERSION#v}"

if [[ -z "${FLAVOR}" ]]; then
    case "$(basename "${INPUT}")" in
        *lubuntu*) FLAVOR="lubuntu" ;;
        *) FLAVOR="minimal" ;;
    esac
fi
[[ -n "${LABEL}" ]] || LABEL="Reims Desktop ${VERSION}"
[[ "${FLAVOR}" == "lubuntu" && "${LABEL}" != *Lubuntu* ]] && LABEL="${LABEL} (Lubuntu)"

BASE="$(basename "${INPUT}")"
STEM="${BASE%.iso}"
# Evita duplicar a versão quando o nome enviado já a contém.
case "${STEM}" in
    *-"${VERSION}") FINAL="${STEM}.iso" ;;
    *) FINAL="${STEM}-${VERSION}.iso" ;;
esac
TARGET="${DEST}/${FINAL}"

mkdir -p "${DEST}"
if [[ "$(cd "$(dirname "${INPUT}")" && pwd)" != "$(cd "${DEST}" && pwd)" ]]; then
    mv -f "${INPUT}" "${TARGET}"
else
    [[ "${INPUT}" == "${TARGET}" ]] || mv -f "${INPUT}" "${TARGET}"
fi
chmod 0644 "${TARGET}"

echo "==> Calculando sha256 de ${FINAL} ($(stat -c %s "${TARGET}") bytes)..."
( cd "${DEST}" && sha256sum "${FINAL}" > "${FINAL}.sha256" )
chmod 0644 "${TARGET}.sha256"

printf 'version=%s\nflavor=%s\nname=%s\npublished_at=%s\nsource=local\n' \
    "${VERSION}" "${FLAVOR}" "${LABEL}" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    > "${TARGET}.meta"
chmod 0644 "${TARGET}.meta"

# Mantém apenas a versão mais recente de cada flavor publicado localmente.
echo "==> Removendo versões locais anteriores (flavor ${FLAVOR})..."
while IFS= read -r meta; do
    iso="${meta%.meta}"
    [[ "$(basename "${iso}")" == "${FINAL}" ]] && continue
    [[ "$(sed -n 's/^source=//p' "${meta}" | head -n1)" == "local" ]] || continue
    [[ "$(sed -n 's/^flavor=//p' "${meta}" | head -n1)" == "${FLAVOR}" ]] || continue
    echo "    x $(basename "${iso}")"
    rm -f "${iso}" "${iso}.sha256" "${meta}"
done < <(find "${DEST}" -maxdepth 1 -type f -name '*.iso.meta' | sort)

"${SCRIPT_DIR}/render-iso-site.sh" "${DEST}"
