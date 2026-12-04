#!/usr/bin/env bash
# ==============================================================================
# Reims ISO site — gera manifest.json e index.html a partir dos arquivos
# presentes no diretório servido por https://reims-desktop.stageapps.com.br.
#
# Cada ISO pode ter um arquivo de metadados "<iso>.meta" (linhas chave=valor):
#
#   version=v0.2.0
#   flavor=minimal|lubuntu
#   name=Reims Desktop 0.2.0
#   published_at=2026-12-02T08:59:47Z
#   source=github|local
#
# Sem .meta o arquivo ainda entra no manifesto (version=local, flavor inferido
# do nome) — assim um ISO copiado à mão nunca desaparece do site.
#
# Uso: render-iso-site.sh <diretorio>
# Requer: jq, sha256sum, stat.
# ==============================================================================
set -euo pipefail

DEST="${1:?uso: render-iso-site.sh <diretorio>}"
command -v jq >/dev/null || { echo "ERRO: jq ausente (apt-get install -y jq)" >&2; exit 1; }

[[ -d "${DEST}" ]] || { echo "ERRO: diretório inexistente: ${DEST}" >&2; exit 1; }

meta_value() {
    # meta_value <arquivo> <chave> -> valor (ou vazio)
    [[ -f "$1" ]] || return 0
    sed -n "s/^$2=//p" "$1" | head -n1
}
entries="$(mktemp)"
trap 'rm -f "${entries}"' EXIT

while IFS= read -r iso; do
    [[ -f "${iso}" ]] || continue
    base="$(basename "${iso}")"
    meta="${iso}.meta"
    sidecar="${iso}.sha256"

    version="$(meta_value "${meta}" version)"
    [[ -n "${version}" ]] || version="local"

    flavor="$(meta_value "${meta}" flavor)"
    if [[ -z "${flavor}" ]]; then
        case "${base,,}" in
            *lubuntu*) flavor="lubuntu" ;;
            *) flavor="minimal" ;;
        esac
    fi

    label="$(meta_value "${meta}" name)"
    [[ -n "${label}" ]] || label="Reims Desktop ${version}"
    [[ "${flavor}" == "lubuntu" ]] && [[ "${label}" != *Lubuntu* ]] && label="${label} (Lubuntu)"

    published="$(meta_value "${meta}" published_at)"
    [[ -n "${published}" ]] || published="$(date -u -r "${iso}" +%Y-%m-%dT%H:%M:%SZ)"

    size="$(stat -c %s "${iso}")"

    # Garante o .sha256 ao lado do arquivo (o flasher baixa esse sidecar e o
    # usuário pode conferir com `sha256sum -c`).
    sha=""
    if [[ -s "${sidecar}" ]]; then
        sha="$(cut -d' ' -f1 "${sidecar}")"
    fi
    if [[ ! "${sha}" =~ ^[0-9a-f]{64}$ ]]; then
        sha="$(sha256sum "${iso}" | cut -d' ' -f1)"
        printf '%s  %s\n' "${sha}" "${base}" > "${sidecar}"
    fi
    chmod 0644 "${sidecar}"

    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
        "${published}" "${version}" "${flavor}" "${base}" "${size}" "${sha}" "${label}" >> "${entries}"
done < <(find "${DEST}" -maxdepth 1 -type f -name '*.iso' | sort)

# Mais recentes primeiro (published_at ISO-8601 ordena lexicograficamente).
sort -r "${entries}" -o "${entries}"

jq -Rn --arg generated_at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" '
    [ inputs | split("\t")
      | {published_at: .[0], version: .[1], flavor: .[2], name: .[3],
         size: (.[4] | tonumber), sha256: .[5], label: .[6],
         url: ("/" + .[3])} ]
    | {generated_at: $generated_at, isos: .}
' < "${entries}" > "${DEST}/.manifest.json.tmp"
chmod 0644 "${DEST}/.manifest.json.tmp"
mv -f "${DEST}/.manifest.json.tmp" "${DEST}/manifest.json"

# Página de download (tema escuro do Reims).
{
    cat <<'HTML'
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Reims Desktop — ISO downloads</title>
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
  header a, footer a { color:#60A5FA; }
  code { font-size:11px; color:#CBD5E1; }
  .meta { color:#94A3B8; font-size:12px; margin-top:6px; word-break:break-all; }
  a.sha { color:#94A3B8; font-size:12px; }
  footer { color:#64748B; font-size:12px; text-align:center; padding:24px; }
</style>
</head>
<body>
<header>
  <h1>Reims Desktop — ISO downloads</h1>
  <p class="sub">The latest images. Download directly or write them with the Reims USB Flasher. <code>.deb</code> packages and the flasher builds are on <a href="https://github.com/joaosantiag0/reims-desktop/releases">GitHub Releases</a>.</p>
</header>
<main>
<ul>
HTML
    while IFS=$'\t' read -r published version flavor base size sha label; do
        human="$(awk -v b="${size}" 'BEGIN{printf "%.2f GiB", b/1024/1024/1024}')"
        printf '  <li>\n    <a class="file" href="/%s">%s</a>\n' "${base}" "${label}"
        printf '    <div class="meta">%s · %s · %s · %s</div>\n' \
            "${version}" "${flavor}" "${human}" "${published}"
        printf '    <div class="meta">sha256 <code>%s</code> · <a class="sha" href="/%s.sha256">checksum</a></div>\n' \
            "${sha}" "${base}"
        printf '  </li>\n'
    done < "${entries}"
    cat <<'HTML'
</ul>
</main>
<footer>Reims Desktop — an independent project with no affiliation with Apple Inc. or upstream Reims.<br>
<a href="https://github.com/joaosantiag0/reims-desktop">GitHub</a> ·
<a href="https://github.com/joaosantiag0/reims-desktop/releases">Releases</a> ·
<a href="/manifest.json">manifest.json</a></footer>
</body>
</html>
HTML
} > "${DEST}/.index.html.tmp"
chmod 0644 "${DEST}/.index.html.tmp"
mv -f "${DEST}/.index.html.tmp" "${DEST}/index.html"

echo "==> Site renderizado: $(find "${DEST}" -maxdepth 1 -name '*.iso' | wc -l) ISO(s) em ${DEST}"
