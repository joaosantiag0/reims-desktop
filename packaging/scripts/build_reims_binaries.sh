#!/usr/bin/env bash
# ==============================================================================
# Script de Compilação e Empacotamento do reims-vgpu e QEMU
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DIST_DIR="${REPO_ROOT}/dist"
STAGE_DIR="${REPO_ROOT}/build/stage-reims-vgpu"
SRC_CACHE="${REPO_ROOT}/build/reims-vgpu-src"

UPSTREAM_BUILD=""
for arg in "${@:-}"; do
    case "${arg}" in
        --upstream)
            UPSTREAM_BUILD=true
            ;;
        --mock|--stable|--simulated)
            # --mock é o nome usado por CI/testes (build_all.sh --mock) e precisa
            # ser sinônimo de "sem toolchain": antes caía no *) silenciosamente e
            # o runner Linux acabava clonando/compilando o upstream.
            UPSTREAM_BUILD=false
            ;;
        *)
            ;;
    esac
done

# Padrão: upstream em Linux x86_64 (host real de build da ISO), simulado fora.
# Isso garante que a ISO instale o stack REAL (reims-ctl/reims-util Rust + QEMU
# custom com vGPU) — nada de stubs no sistema instalado.
# REIMS_STABLE=1 (ou --stable/--simulated/--mock) força o modo simulado para
# CI/testes sem toolchain Rust/QEMU.
if [[ -z "${UPSTREAM_BUILD}" ]]; then
    if [[ "${REIMS_STABLE:-0}" == "1" ]]; then
        UPSTREAM_BUILD=false
    elif [[ "$(uname -s)" == "Linux" ]] && [[ "$(uname -m)" == "x86_64" ]]; then
        UPSTREAM_BUILD=true
    else
        UPSTREAM_BUILD=false
    fi
fi

# Garante toolchain Rust quando for compilar upstream (ex.: build como root no
# host da ISO, sem cargo ainda).
if [[ "${UPSTREAM_BUILD}" == "true" ]] && ! command -v cargo >/dev/null 2>&1; then
    echo "==> cargo não encontrado; instalando rustup (toolchain mínima)..."
    curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain stable --profile minimal
    # shellcheck disable=SC1091
    source "${HOME}/.cargo/env"
fi

echo "==> Iniciando compilação do pacote reims-vgpu (amd64)..."

# Versão do pacote: sobrescreva com REIMS_VERSION (ex.: 0.1.0+build.20261124)
REIMS_VERSION="${REIMS_VERSION:-0.1.0}"

rm -rf "${STAGE_DIR}"
mkdir -p "${STAGE_DIR}/DEBIAN" \
         "${STAGE_DIR}/usr/bin" \
         "${STAGE_DIR}/usr/lib/reims" \
         "${DIST_DIR}"

# Copia controle do pacote e aplica a versão
cp "${REPO_ROOT}/packaging/templates/reims-vgpu/DEBIAN/control" "${STAGE_DIR}/DEBIAN/"
sed -i.bak "s/^Version: .*/Version: ${REIMS_VERSION}/" "${STAGE_DIR}/DEBIAN/control"
rm -f "${STAGE_DIR}/DEBIAN/control.bak"

if [[ "${UPSTREAM_BUILD}" == "true" ]]; then
    echo "==> Clonando e compilando steelbrain/reims-vgpu em ambiente Linux..."
    if [[ ! -d "${SRC_CACHE}" ]]; then
        git clone https://github.com/steelbrain/reims-vgpu "${SRC_CACHE}"
    else
        git -C "${SRC_CACHE}" pull
    fi

    cd "${SRC_CACHE}"
    # Compila QEMU e ctl se ainda não existirem
    if [[ ! -f "${HOME}/.local/share/reims-ctl/qemu/current/bin/qemu-system-x86_64" ]]; then
        scripts/install-ctl.sh --yes || true
    else
        scripts/install-ctl.sh --yes --skip-qemu || true
    fi

    if [[ -f "${HOME}/.cargo/bin/reims-ctl" ]]; then
        cp "${HOME}/.cargo/bin/reims-ctl" "${STAGE_DIR}/usr/bin/reims-desktop-ctl"
        cp "${HOME}/.cargo/bin/reims-util" "${STAGE_DIR}/usr/bin/reims-desktop-util"
        ln -sf reims-desktop-ctl "${STAGE_DIR}/usr/bin/reims-ctl"
        ln -sf reims-desktop-util "${STAGE_DIR}/usr/bin/reims-util"
    fi
    if [[ -d "${HOME}/.local/share/reims-ctl/qemu/current/bin" ]]; then
        cp -r "${HOME}/.local/share/reims-ctl/qemu/current/bin/"* "${STAGE_DIR}/usr/lib/reims/"
    fi
else
    echo "==> [MODO ESTÁVEL/SIMULADO] Empacotando binários do reims-vgpu..."
    cp "${REPO_ROOT}/packaging/templates/reims-vgpu/usr/bin/reims-desktop-ctl" "${STAGE_DIR}/usr/bin/reims-desktop-ctl"
    chmod +x "${STAGE_DIR}/usr/bin/reims-desktop-ctl"
    sed -i.bak "s/^VERSION=\"0.1.0\"/VERSION=\"${REIMS_VERSION}\"/" "${STAGE_DIR}/usr/bin/reims-desktop-ctl"
    rm -f "${STAGE_DIR}/usr/bin/reims-desktop-ctl.bak"

    cat << 'EOF' > "${STAGE_DIR}/usr/bin/reims-desktop-util"
#!/usr/bin/env bash
set -euo pipefail
echo "reims-desktop-util (Reims Desktop build 0.1.0)"
EOF

    # NUNCA instalar `reims-ctl`/`reims-util` no modo simulado. Antes este build
    # criava /usr/bin/reims-ctl -> reims-desktop-ctl, e como o ISO é empacotado
    # com --mock (o stack real tem ~1,5 GB e vem no primeiro boot), a máquina
    # recém-instalada respondia `reims-ctl` com o nosso fallback em português:
    # parecia o reims-ctl do steelbrain/reims-vgpu, mas não baixava nada
    # (a "imagem de recuperação do macOS" nunca era baixada) porque o fallback
    # só cria o diretório e o config.json. Sem o nome upstream, `reims-ctl` fica
    # "command not found" até o firstboot instalar o binário Rust de verdade.
    # O GUI continua funcionando: ele cai para `reims-desktop-ctl`.

    if [[ -x "/usr/bin/qemu-system-x86_64" ]]; then
        ln -sf /usr/bin/qemu-system-x86_64 "${STAGE_DIR}/usr/lib/reims/qemu-system-x86_64"
    else
        cat << 'EOF' > "${STAGE_DIR}/usr/lib/reims/qemu-system-x86_64"
#!/usr/bin/env bash
set -euo pipefail
echo "QEMU emulator version 9.0.0 (qemu-reims-vgpu)"
EOF
        chmod +x "${STAGE_DIR}/usr/lib/reims/qemu-system-x86_64"
    fi

    touch "${STAGE_DIR}/usr/lib/reims/libreims_vgpu.so"
fi

# Ajusta permissões (chmod não deve seguir symlinks, ex. o QEMU do sistema)
chmod 755 "${STAGE_DIR}/DEBIAN"
for f in "${STAGE_DIR}/usr/bin/"* "${STAGE_DIR}/usr/lib/reims/"*; do
    [[ -L "${f}" ]] || chmod 755 "${f}"
done

# Gera o pacote Debian
OUTPUT_DEB="${DIST_DIR}/reims-vgpu_${REIMS_VERSION}_amd64.deb"
python3 "${SCRIPT_DIR}/make_deb.py" "${STAGE_DIR}" "${OUTPUT_DEB}"

echo "==> Pacote reims-vgpu gerado com sucesso em: ${OUTPUT_DEB}"
