#!/usr/bin/env bash
# ==============================================================================
# Sincroniza as ISOs mais recentes do GitHub Releases para o diretório servido
# por https://reims-desktop.stageapps.com.br (nginx + Traefik).
#
# Roda na VPS: baixa direto do GitHub (sem passar pelo runner) e mantém apenas
# as N ISOs mais novas, regenerando index.html e manifest.json.
#
# As releases podem reutilizar o MESMO nome de asset (ex.:
# reims-os-lubuntu-24.04-amd64.iso) em mais de uma tag, então cada arquivo é
# salvo como "<nome>-<tag>.iso" para não colidir.
#
# Só apaga arquivos que ele mesmo baixou (lista em .github-managed): ISOs
# enviados por outros caminhos (ex.: o Lubuntu grande, via publish-local-iso.sh)
# são preservados. O manifest/index são gerados por render-iso-site.sh.
#
# Uso: sync-isos.sh <owner/repo> <diretorio> [manter]
# Requer: curl, jq, sha256sum e render-iso-site.sh ao lado deste script.
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="${1:?uso: sync-isos.sh <owner/repo> <diretorio> [manter]}"
DEST="${2:?uso: sync-isos.sh <owner/repo> <diretorio> [manter]}"
KEEP="${3:-5}"

command -v curl >/dev/null || { echo "ERRO: curl ausente" >&2; exit 1; }
command -v jq >/dev/null || { echo "ERRO: jq ausente (apt-get install -y jq)" >&2; exit 1; }

mkdir -p "${DEST}"
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

echo "==> Consultando releases de ${REPO}..."
API="https://api.github.com/repos/${REPO}/releases?per_page=50"
if ! curl -fsSL --retry 3 -H "Accept: application/vnd.github+json" \
        -H "User-Agent: reims-iso-site" "${API}" -o "${WORK}/releases.json"; then
    echo "ERRO: falha ao consultar a API do GitHub (rate limit?)" >&2
    exit 1
fi

# Uma linha por asset .iso, ordenada por published_at desc (a API já vem assim).
# Formato: published_at<TAB>tag<TAB>nome<TAB>url<TAB>tamanho<TAB>sha256_url
jq -r '
  [ .[] | select(.draft == false) | . as $r
    | ($r.assets[] | select(.name | ascii_downcase | endswith(".iso"))) as $a
    | {
        published_at: ($r.published_at // $r.created_at),
        tag: $r.tag_name,
        name: $a.name,
        url: $a.browser_download_url,
        size: $a.size,
        sha_url: ([ $r.assets[] | select(.name == ($a.name + ".sha256")) | .browser_download_url ] | first // "")
      }
  ] | sort_by(.published_at) | reverse | .[]
  | [.published_at, .tag, .name, .url, (.size|tostring), .sha_url] | @tsv
' "${WORK}/releases.json" | head -n "${KEEP}" > "${WORK}/keep.tsv"

if [ ! -s "${WORK}/keep.tsv" ]; then
    echo "ERRO: nenhuma ISO encontrada nos releases de ${REPO}" >&2
    exit 1
fi

# Nome local único por versão: reims-os-lubuntu-24.04-amd64-v0.2.0.iso
local_name() { printf '%s-%s.iso' "${1%.iso}" "${2}"; }

: > "${WORK}/keep_names"
echo "==> ISOs a manter (${KEEP} mais recentes):"
while IFS=$'\t' read -r _published tag name _url _size _sha; do
    lname="$(local_name "${name}" "${tag}")"
    echo "${lname}" >> "${WORK}/keep_names"
    printf '    %s\n' "${lname}"
done < "${WORK}/keep.tsv"

# Baixa o que falta (ou cujo tamanho diverge) e grava os metadados do site.
while IFS=$'\t' read -r published tag name url size sha_url; do
    lname="$(local_name "${name}" "${tag}")"
    target="${DEST}/${lname}"
    if [ -f "${target}" ] && [ "$(stat -c %s "${target}")" = "${size}" ]; then
        echo "    = ${lname} (já presente)"
    else
        echo "    ↓ ${lname}"
        curl -fL --retry 3 --retry-delay 2 -H "User-Agent: reims-iso-site" \
            -o "${target}.part" "${url}"
        mv -f "${target}.part" "${target}"
    fi
    chmod 0644 "${target}"

    sidecar="${DEST}/${lname}.sha256"
    if [ -n "${sha_url}" ]; then
        raw="${WORK}/sidecar"
        if curl -fsSL --retry 3 -H "User-Agent: reims-iso-site" -o "${raw}" "${sha_url}"; then
            hash=$(tr -s ' \t' '\n' < "${raw}" | grep -Eim1 '^[0-9a-f]{64}$' || true)
            [ -n "${hash}" ] && printf '%s  %s\n' "${hash}" "${lname}" > "${sidecar}"
        fi
    fi
    if [ ! -s "${sidecar}" ]; then
        ( cd "${DEST}" && sha256sum "${lname}" > "${lname}.sha256" )
    fi
    chmod 0644 "${sidecar}"

    # O flavor vem do nome do asset: o repositório só publica o remaster do
    # Lubuntu, mas um asset de flavor diferente não pode ser rotulado errado.
    case "${name,,}" in
        *lubuntu*) flavor="lubuntu" ;;
        *) flavor="custom" ;;
    esac

    {
        printf 'version=%s\n' "${tag#v}"
        printf 'flavor=%s\n' "${flavor}"
        printf 'name=Reims Desktop %s\n' "${tag#v}"
        printf 'published_at=%s\n' "${published}"
        printf 'source=github\n'
    } > "${target}.meta"
    chmod 0644 "${target}.meta"
done < "${WORK}/keep.tsv"

# Remove somente as ISOs que este script baixou em execuções anteriores.
echo "==> Removendo versões antigas (gerenciadas pelo GitHub)..."
managed="${DEST}/.github-managed"
if [ -f "${managed}" ]; then
    while IFS= read -r base; do
        [ -n "${base}" ] || continue
        if ! grep -Fxq "${base}" "${WORK}/keep_names"; then
            echo "    x ${base}"
            rm -f "${DEST}/${base}" "${DEST}/${base}.sha256" "${DEST}/${base}.meta"
        fi
    done < "${managed}"
fi
cp -f "${WORK}/keep_names" "${managed}"
chmod 0644 "${managed}"

# Sidecars/metas órfãos e restos de download.
while IFS= read -r file; do
    iso="${file%.sha256}"
    [ -f "${iso}" ] || rm -f "${file}"
done < <(find "${DEST}" -maxdepth 1 -type f -name '*.iso.sha256' | sort)
while IFS= read -r file; do
    iso="${file%.meta}"
    [ -f "${iso}" ] || rm -f "${file}"
done < <(find "${DEST}" -maxdepth 1 -type f -name '*.iso.meta' | sort)
rm -f "${DEST}"/*.part

"${SCRIPT_DIR}/render-iso-site.sh" "${DEST}"
