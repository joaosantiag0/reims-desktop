#!/usr/bin/env bash
# ==============================================================================
# Reims Desktop: aplica a identidade visual (branding) a um rootfs e/ou à
# árvore de boot da ISO.
#
# Uso:
#   apply_customization.sh <rootfs-dir> [iso-stage-dir]
#
#   rootfs-dir     Raiz do sistema de arquivos que virará o SquashFS
#                  (ex.: build/iso-build/chroot).
#   iso-stage-dir  (opcional) Diretório da árvore da ISO já montada
#                  (ex.: build/iso-build/image) para aplicar tema do GRUB.
#
# Este script é chamado pelo build_iso.sh antes do mksquashfs e da geração da
# ISO, garantindo que a customização de iso-builder/customization/** realmente
# chegue à imagem. Não depende de caminhos absolutos de desenvolvimento.
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CUSTOM_DIR="${REPO_ROOT}/iso-builder/customization"
CONFIG_DIR="${REPO_ROOT}/iso-builder/config"

DRY_RUN=false
POSITIONAL=()
for arg in "$@"; do
    case "${arg}" in
        --dry-run) DRY_RUN=true ;;
        *) POSITIONAL+=("${arg}") ;;
    esac
done

ROOTFS="${POSITIONAL[0]:-}"
ISO_STAGE="${POSITIONAL[1]:-}"

die() { echo "ERRO: $*" >&2; exit 1; }

# sed_inplace portátil (GNU x BSD/macOS): BSD exige sufixo de backup.
sed_inplace() {
    if sed --version >/dev/null 2>&1; then
        sed -i "$@"
    else
        sed -i '' "$@"
    fi
}

if [[ "${DRY_RUN}" == "true" ]]; then
    for f in \
        "${CUSTOM_DIR}/reims-logo.png" \
        "${CUSTOM_DIR}/lxqt.conf" \
        "${CUSTOM_DIR}/reims-touchpad.sh" \
        "${CUSTOM_DIR}/grub/theme.txt" \
        "${CUSTOM_DIR}/grub/50_reims_theme.cfg" \
        "${CONFIG_DIR}/calamares/settings.conf" \
        "${CONFIG_DIR}/calamares/branding/reims/branding.desc"; do
        [[ -f "${f}" ]] || die "asset de customização ausente: ${f}"
    done
    echo "✓ apply_customization.sh validado (dry-run)."
    exit 0
fi

[[ -n "${ROOTFS}" ]] || die "uso: apply_customization.sh <rootfs-dir> [iso-stage-dir]"
[[ -d "${ROOTFS}" ]] || die "rootfs ${ROOTFS} não encontrado"

echo "==> Aplicando customização do Reims Desktop em ${ROOTFS}..."

# 1. Validação dos assets obrigatórios
required_files=(
    "${CUSTOM_DIR}/wallpaper.svg"
    "${CUSTOM_DIR}/reims-wallpaper.png"
    "${CUSTOM_DIR}/reims-logo.png"
    "${CUSTOM_DIR}/pcmanfm-qt-desktop.conf"
    "${CUSTOM_DIR}/lxqt.conf"
    "${CUSTOM_DIR}/90-touchpad.conf"
    "${CUSTOM_DIR}/reims-touchpad.sh"
    "${CUSTOM_DIR}/reims-touchpad.desktop"
    "${CUSTOM_DIR}/reims-installer-prompt.py"
    "${CUSTOM_DIR}/remove-packages.list"
    "${CUSTOM_DIR}/grub/theme.txt"
    "${CUSTOM_DIR}/grub/background.png"
    "${CONFIG_DIR}/calamares/settings.conf"
    "${CONFIG_DIR}/calamares/branding/reims/branding.desc"
)
for f in "${required_files[@]}"; do
    [[ -f "${f}" ]] || die "asset de customização ausente: ${f}"
done

# 2. Wallpaper (SVG + PNG) e substituição dos wallpapers herdados
mkdir -p "${ROOTFS}/usr/share/backgrounds"
cp -f "${CUSTOM_DIR}/wallpaper.svg" "${ROOTFS}/usr/share/backgrounds/reims-wallpaper.svg"
cp -f "${CUSTOM_DIR}/reims-wallpaper.png" "${ROOTFS}/usr/share/backgrounds/reims-wallpaper.png"
if [[ -d "${ROOTFS}/usr/share/lubuntu/wallpapers" ]]; then
    for wp in "${ROOTFS}/usr/share/lubuntu/wallpapers"/*; do
        [[ -f "${wp}" ]] && cp -f "${CUSTOM_DIR}/reims-wallpaper.png" "${wp}"
    done
fi

# 3. Tema do GRUB (rootfs + /boot)
mkdir -p "${ROOTFS}/usr/share/grub/themes/reims" "${ROOTFS}/boot/grub/themes/reims"
cp -rf "${CUSTOM_DIR}/grub/." "${ROOTFS}/usr/share/grub/themes/reims/"
cp -rf "${CUSTOM_DIR}/grub/." "${ROOTFS}/boot/grub/themes/reims/"
for legacy in \
    "${ROOTFS}/usr/share/grub/themes/lubuntu-grub-theme" \
    "${ROOTFS}/boot/grub/themes/lubuntu-grub-theme"; do
    [[ -d "${legacy}" ]] && cp -rf "${CUSTOM_DIR}/grub/." "${legacy}/"
done

mkdir -p "${ROOTFS}/etc/default/grub.d"
cp -f "${CUSTOM_DIR}/grub/50_reims_theme.cfg" "${ROOTFS}/etc/default/grub.d/50_reims_theme.cfg"
if [[ -f "${ROOTFS}/etc/default/grub" ]]; then
    sed_inplace 's/^GRUB_DISTRIBUTOR=.*/GRUB_DISTRIBUTOR="Reims Desktop"/' "${ROOTFS}/etc/default/grub" || true
    if grep -q "^GRUB_THEME=" "${ROOTFS}/etc/default/grub"; then
        sed_inplace 's|^GRUB_THEME=.*|GRUB_THEME="/usr/share/grub/themes/reims/theme.txt"|' "${ROOTFS}/etc/default/grub" || true
    else
        echo 'GRUB_THEME="/usr/share/grub/themes/reims/theme.txt"' >> "${ROOTFS}/etc/default/grub"
    fi
fi

# 4. Configuração do LXQt (tema escuro) em /etc/xdg e no skel
for CONFIG_BASE in \
    "${ROOTFS}/etc/xdg/xdg-Lubuntu" \
    "${ROOTFS}/etc/xdg" \
    "${ROOTFS}/etc/skel/.config"; do
    mkdir -p "${CONFIG_BASE}/pcmanfm-qt/lxqt" "${CONFIG_BASE}/lxqt"
    cp -f "${CUSTOM_DIR}/pcmanfm-qt-desktop.conf" "${CONFIG_BASE}/pcmanfm-qt/lxqt/settings.conf"
    cp -f "${CUSTOM_DIR}/lxqt.conf" "${CONFIG_BASE}/lxqt/lxqt.conf"
done

# 5. Tema oficial do LXQt
mkdir -p "${ROOTFS}/usr/share/lxqt/themes/reims"
cp -rf "${CUSTOM_DIR}/theme/reims/." "${ROOTFS}/usr/share/lxqt/themes/reims/"

# 6. Ícones do Reims Desktop (pixmaps e Calamares)
mkdir -p "${ROOTFS}/usr/share/pixmaps"
for icon_name in reims-logo.png reims-desktop.png reims-gui.png calamares.png; do
    cp -f "${CUSTOM_DIR}/reims-logo.png" "${ROOTFS}/usr/share/pixmaps/${icon_name}"
done

# 6b. Bloatware: remove os pacotes de remove-packages.list do rootfs.
# Sem rede: só pacotes já instalados são removidos (dpkg --purge), com fallback
# para `apt-get purge` quando houver cache local. Nunca falha o build quando o
# pacote não existe ou é protegido.
REMOVE_LIST="${CUSTOM_DIR}/remove-packages.list"
if [[ -f "${ROOTFS}/usr/bin/dpkg" ]]; then
    remove_pkgs=()
    while IFS= read -r pkg; do
        [[ -z "${pkg}" || "${pkg}" == \#* ]] && continue
        pkg="${pkg%%[[:space:]]*}"
        [[ -n "${pkg}" ]] || continue
        if chroot "${ROOTFS}" dpkg-query -W -f='${Status}' "${pkg}" 2>/dev/null \
            | grep -q "install ok installed"; then
            remove_pkgs+=("${pkg}")
        fi
    done < "${REMOVE_LIST}"

    if [[ ${#remove_pkgs[@]} -gt 0 ]]; then
        echo "==> Removendo ${#remove_pkgs[@]} pacote(s) de bloatware do rootfs..."
        if ! chroot "${ROOTFS}" dpkg --purge --force-depends "${remove_pkgs[@]}" >/dev/null 2>&1; then
            echo "AVISO: dpkg --purge parcialmente aplicado; tentando apt-get purge..." >&2
            chroot "${ROOTFS}" apt-get purge -y "${remove_pkgs[@]}" >/dev/null 2>&1 || true
        fi
    else
        echo "==> Nenhum pacote de remove-packages.list instalado no rootfs."
    fi
fi

# 7. Plymouth (splash de boot)
if [[ -f "${ROOTFS}/usr/share/plymouth/ubuntu-logo.png" ]]; then
    cp -f "${CUSTOM_DIR}/reims-logo.png" "${ROOTFS}/usr/share/plymouth/ubuntu-logo.png"
fi
if [[ -d "${ROOTFS}/usr/share/plymouth/themes/spinner" ]]; then
    cp -f "${CUSTOM_DIR}/reims-logo.png" "${ROOTFS}/usr/share/plymouth/themes/spinner/watermark.png"
    cp -f "${CUSTOM_DIR}/reims-logo.png" "${ROOTFS}/usr/share/plymouth/themes/spinner/bgrt-fallback.png"
    # O splash precisa usar o tema cujo logo acabamos de substituir.
    mkdir -p "${ROOTFS}/etc/plymouth"
    cat > "${ROOTFS}/etc/plymouth/plymouthd.conf" <<'PLYMOUTH'
[Daemon]
Theme=spinner
ShowDelay=0
DeviceTimeout=8
PLYMOUTH
fi

# 8. Branding e configuração do Calamares
mkdir -p "${ROOTFS}/etc/calamares/branding/reims" "${ROOTFS}/etc/calamares/modules"
if [[ -d "${ROOTFS}/etc/calamares/branding/lubuntu" ]]; then
    cp -rf "${ROOTFS}/etc/calamares/branding/lubuntu/." "${ROOTFS}/etc/calamares/branding/reims/"
fi
cp -rf "${CONFIG_DIR}/calamares/branding/reims/." "${ROOTFS}/etc/calamares/branding/reims/"
cp -f "${CONFIG_DIR}/calamares/settings.conf" "${ROOTFS}/etc/calamares/settings.conf"
if [[ -d "${CONFIG_DIR}/calamares/modules" ]]; then
    cp -rf "${CONFIG_DIR}/calamares/modules/." "${ROOTFS}/etc/calamares/modules/"
fi
for branding_dir in "${ROOTFS}/etc/calamares/branding/lubuntu" "${ROOTFS}/etc/calamares/branding/reims"; do
    [[ -d "${branding_dir}" ]] || continue
    for icon_name in welcome.png logo.png icon.png; do
        cp -f "${CUSTOM_DIR}/reims-logo.png" "${branding_dir}/${icon_name}"
    done
done
rm -f "${ROOTFS}/etc/calamares/modules/pkgselect"* || true

# 9. Prompt de boas-vindas do Live CD (Live vs Instalar)
mkdir -p "${ROOTFS}/usr/bin"
cp -f "${CUSTOM_DIR}/reims-installer-prompt.py" "${ROOTFS}/usr/bin/reims-installer-prompt"

# Entra direto na sessão live (sem tela de login) e abre o prompt "Experimentar
# ou Instalar" automaticamente. O autologin é removido do sistema instalado pelo
# módulo reims_live_cleanup do Calamares; o autostart tem guarda de mídia live.
mkdir -p "${ROOTFS}/etc/sddm.conf.d" "${ROOTFS}/etc/xdg/autostart"
cp -f "${CUSTOM_DIR}/reims-live-autologin.conf" \
    "${ROOTFS}/etc/sddm.conf.d/10-reims-live-autologin.conf"
cp -f "${CUSTOM_DIR}/reims-install-prompt.desktop" \
    "${ROOTFS}/etc/xdg/autostart/reims-install-prompt.desktop"
chmod 755 "${ROOTFS}/usr/bin/reims-installer-prompt"

# 10. Suporte a touchpad (tap-to-click e gestures)
mkdir -p "${ROOTFS}/etc/X11/xorg.conf.d" "${ROOTFS}/usr/share/X11/xorg.conf.d"
cp -f "${CUSTOM_DIR}/90-touchpad.conf" "${ROOTFS}/etc/X11/xorg.conf.d/90-touchpad.conf"
cp -f "${CUSTOM_DIR}/90-touchpad.conf" "${ROOTFS}/usr/share/X11/xorg.conf.d/90-touchpad.conf"
cp -f "${CUSTOM_DIR}/reims-touchpad.sh" "${ROOTFS}/usr/bin/reims-touchpad"
chmod 755 "${ROOTFS}/usr/bin/reims-touchpad"
mkdir -p "${ROOTFS}/etc/xdg/autostart" "${ROOTFS}/etc/X11/Xsession.d"
cp -f "${CUSTOM_DIR}/reims-touchpad.desktop" "${ROOTFS}/etc/xdg/autostart/reims-touchpad.desktop"
cp -f "${CUSTOM_DIR}/reims-touchpad.sh" "${ROOTFS}/etc/X11/Xsession.d/99-reims-touchpad"
chmod 755 "${ROOTFS}/etc/X11/Xsession.d/99-reims-touchpad"

# 11. Autostart do Reims Desktop Control Center
mkdir -p "${ROOTFS}/etc/xdg/autostart"
cat << 'EOF' > "${ROOTFS}/etc/xdg/autostart/reims-desktop.desktop"
[Desktop Entry]
Type=Application
Name=Reims Desktop Control
Name[pt_BR]=Painel de Controle Reims Desktop
Name[es_ES]=Panel de Control Reims Desktop
Comment=Launch Reims Desktop Control automatically on login
Comment[pt_BR]=Iniciar Painel de Controle Reims Desktop automaticamente ao entrar
Comment[es_ES]=Iniciar Panel de Control Reims Desktop automáticamente al iniciar sesión
Exec=/usr/bin/reims-desktop
Icon=/usr/share/pixmaps/reims-logo.png
Terminal=false
StartupNotify=false
Categories=System;Emulator;Qt;
X-LXQt-Need-Tray=true
EOF
chmod 644 "${ROOTFS}/etc/xdg/autostart/reims-desktop.desktop"

# 12. Árvore da ISO: tema do GRUB e entradas de boot
if [[ -n "${ISO_STAGE}" ]]; then
    [[ -d "${ISO_STAGE}" ]] || die "iso-stage ${ISO_STAGE} não encontrado"
    echo "==> Aplicando tema do GRUB na árvore da ISO em ${ISO_STAGE}..."
    mkdir -p "${ISO_STAGE}/boot/grub/themes/reims" "${ISO_STAGE}/.disk"
    cp -rf "${CUSTOM_DIR}/grub/." "${ISO_STAGE}/boot/grub/themes/reims/"
    if [[ -d "${ISO_STAGE}/boot/grub/themes/lubuntu-grub-theme" ]]; then
        cp -rf "${CUSTOM_DIR}/grub/." "${ISO_STAGE}/boot/grub/themes/lubuntu-grub-theme/"
    fi
    cp -f "${CUSTOM_DIR}/grub/background.png" "${ISO_STAGE}/boot/grub/splash.png" 2>/dev/null || true
    cp -f "${CUSTOM_DIR}/grub/background.png" "${ISO_STAGE}/boot/grub/background.png" 2>/dev/null || true

    for CFG in "${ISO_STAGE}/boot/grub/grub.cfg" "${ISO_STAGE}/boot/grub/loopback.cfg"; do
        [[ -f "${CFG}" ]] || continue
        sed_inplace 's/Try or Install Lubuntu/Experimentar ou Instalar o Reims Desktop/g' "${CFG}" || true
        sed_inplace 's/Lubuntu (safe graphics)/Reims Desktop (Modo Seguro \/ Safe Graphics)/g' "${CFG}" || true
        sed_inplace 's/OEM install (for manufacturers)/Instalação OEM Reims Desktop/g' "${CFG}" || true
        sed_inplace 's/Lubuntu/Reims Desktop/g' "${CFG}" || true
        if ! grep -q "themes/reims/theme.txt" "${CFG}"; then
            # Prepend portátil (sem o "1i\" específico do GNU sed).
            tmp_cfg="$(mktemp)"
            {
                printf '%s\n' 'set theme=/boot/grub/themes/reims/theme.txt' \
                    'insmod png' 'insmod gfxterm' 'insmod gfxmenu' \
                    'set gfxmode=auto' 'terminal_output gfxterm'
                cat "${CFG}"
            } > "${tmp_cfg}"
            cat "${tmp_cfg}" > "${CFG}"
            rm -f "${tmp_cfg}"
        fi
    done

    echo "Reims Desktop 24.04 LTS - Release amd64" > "${ISO_STAGE}/.disk/info"
fi

echo "✓ Customização do Reims Desktop aplicada com sucesso."
