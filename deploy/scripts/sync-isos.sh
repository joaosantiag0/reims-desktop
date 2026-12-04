#!/usr/bin/env bash
# ==============================================================================
# Sincroniza as ISOs mais recentes do GitHub Releases para o diretório servido
# por https://reims-desktop.stageapps.com.br (nginx + Traefik).
#
# Roda na VPS: baixa direto do GitHub (sem passar pelo runner) e mantém apenas
# as N ISOs mais novas, regenerando index.html e manifest.json.
#
# As releases do projeto usam o MESMO nome de asset (reims-os-24.04-amd64.iso)
# em todas as tags, então cada arquivo é salvo como
# "<nome>-<tag>.iso" (ex.: reims-os-24.04-amd64-v0.2.0.iso) para não colidir.
#
# Uso: sync-isos.sh <owner/repo> <diretorio> [manter]
# Requer: curl, jq, sha256sum.
# ==============================================================================
set -euo pipefail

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

# Nome local único por versão: reims-os-24.04-amd64-v0.2.0.iso
local_name() { printf '%s-%s.iso' "${1%.iso}" "${2}"; }

: > "${WORK}/keep_names"
echo "==> ISOs a manter (${KEEP} mais recentes):"
while IFS=$'\t' read -r _published tag name _url _size _sha; do
    lname="$(local_name "${name}" "${tag}")"
    echo "${lname}" >> "${WORK}/keep_names"
    printf '    %s\n' "${lname}"
done < "${WORK}/keep.tsv"

# Baixa o que falta (ou cujo tamanho diverge) e garante o .sha256.
while IFS=$'\t' read -r _published tag name url size sha_url; do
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
done < "${WORK}/keep.tsv"

# Remove ISOs antigas (fora da lista) e sidecars órfãos.
echo "==> Removendo versões antigas..."
while IFS= read -r file; do
    base="$(basename "${file}")"
    if ! grep -Fxq "${base}" "${WORK}/keep_names"; then
        echo "    x ${base}"
        rm -f "${file}"
    fi
done < <(find "${DEST}" -maxdepth 1 -type f -name '*.iso' | sort)
while IFS= read -r file; do
    base="$(basename "${file}" .sha256)"
    if [ ! -f "${DEST}/${base}" ]; then
        rm -f "${file}"
    fi
done < <(find "${DEST}" -maxdepth 1 -type f -name '*.iso.sha256' | sort)
rm -f "${DEST}"/*.part

# manifest.json (consumível pelo Reims USB Flasher)
echo "==> Gerando manifest.json..."
{
    printf '{\n  "generated_at": "%s",\n  "isos": [\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    first=1
    while IFS=$'\t' read -r published tag name url size sha_url; do
        lname="$(local_name "${name}" "${tag}")"
        sha="$(cut -d' ' -f1 "${DEST}/${lname}.sha256" 2>/dev/null || true)"
        [ -n "${sha}" ] || sha="$(sha256sum "${DEST}/${lname}" | cut -d' ' -f1)"
        [ "${first}" = 1 ] || printf ',\n'
        first=0
        printf '    {"name": "%s", "version": "%s", "url": "/%s", "size": %s, "sha256": "%s", "published_at": "%s"}' \
            "${lname}" "${tag}" "${lname}" "${size}" "${sha}" "${published}"
    done < "${WORK}/keep.tsv"
    printf '\n  ]\n}\n'
} > "${DEST}/manifest.json"
chmod 0644 "${DEST}/manifest.json"

# index.html simples (tema escuro do Reims)
echo "==> Gerando index.html..."
{
    cat <<'HTML'
<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Reims OS — ISOs</title>
<style>
  :root { color-scheme: dark; }
  body { margin:0; min-height:100vh; background:#121418; color:#F1F5F9;
         font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; }
  header { padding:28px 24px; background:#1A1D24; border-bottom:1px solid #2B303B; }
  h1 { margin:0 0 6px; font-size:22px; }
  p.sub { margin:0; color:#94A3B8; font-size:13px; }
  main { max-width:920px; margin:0 auto; padding:24px; }
  ul { list-style:none; padding:0; margin:0; display:grid; gap:12px; }
  li { background:#1A1D24; border:1px solid #2B303B; border-radius:10px; padding:14px 16px; }
  a.file { color:#60A5FA; text-decoration:none; font-weight:600; }
  a.file:hover { text-decoration:underline; }
  .meta { color:#94A3B8; font-size:12px; margin-top:6px; word-break:break-all; }
  a.sha { color:#94A3B8; font-size:12px; }
  footer { color:#64748B; font-size:12px; text-align:center; padding:24px; }
</style>
</head>
<body>
<header>
  <h1>Reims OS — ISOs</h1>
  <p class="sub">As versões mais recentes. Baixe ou grave com o Reims USB Flasher.</p>
</header>
<main>
<ul>
HTML
    while IFS=$'\t' read -r published tag name url size sha_url; do
        lname="$(local_name "${name}" "${tag}")"
        human="$(awk -v b="${size}" 'BEGIN{printf "%.2f GiB", b/1024/1024/1024}')"
        sha="$(cut -d' ' -f1 "${DEST}/${lname}.sha256" 2>/dev/null || true)"
        printf '  <li>\n    <a class="file" href="/%s">%s</a>\n' "${lname}" "${lname}"
        printf '    <div class="meta">%s · %s · %s</div>\n' "${tag}" "${human}" "${published}"
        printf '    <div class="meta">sha256 %s · <a class="sha" href="/%s.sha256">checksum</a></div>\n' "${sha}" "${lname}"
        printf '  </li>\n'
    done < "${WORK}/keep.tsv"
    cat <<'HTML'
</ul>
</main>
<footer>Reims Desktop — projeto independente, sem vínculo com a Apple Inc. ou com o Reims upstream.</footer>
</body>
</html>
HTML
} > "${DEST}/index.html"
chmod 0644 "${DEST}/index.html"

echo "==> Pronto: $(find "${DEST}" -maxdepth 1 -name '*.iso' | wc -l) ISO(s) em ${DEST}"
