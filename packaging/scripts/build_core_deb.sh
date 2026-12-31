#!/usr/bin/env bash
set -euo pipefail

# Diretórios base
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DIST_DIR="${REPO_ROOT}/dist"
STAGE_DIR="${REPO_ROOT}/build/stage-reims-core"

# Versão do pacote: sobrescreva com REIMS_VERSION (ex.: 0.1.0+build.20261124)
REIMS_VERSION="${REIMS_VERSION:-0.1.0}"

echo "==> Iniciando empacotamento do reims-core..."

# Limpeza e preparação
rm -rf "${STAGE_DIR}"
mkdir -p "${STAGE_DIR}" "${DIST_DIR}"

# Copia arquivos do template
cp -r "${REPO_ROOT}/packaging/templates/reims-core/"* "${STAGE_DIR}/"

# Injeta tema oficial do GRUB do Reims Desktop no pacote reims-core
mkdir -p "${STAGE_DIR}/usr/share/grub/themes/reims" "${STAGE_DIR}/etc/default/grub.d"
cp -rf "${REPO_ROOT}/iso-builder/customization/grub/"* "${STAGE_DIR}/usr/share/grub/themes/reims/"
cp -f "${REPO_ROOT}/iso-builder/customization/grub/50_reims_theme.cfg" "${STAGE_DIR}/etc/default/grub.d/50_reims_theme.cfg"
chmod -R 644 "${STAGE_DIR}/usr/share/grub/themes/reims/"*
chmod 644 "${STAGE_DIR}/etc/default/grub.d/50_reims_theme.cfg"

# Empacota os demais assets que reims-boot-theme-apply, reims-touchpad, o
# Calamares e o LXQt esperam em tempo de execução. Sem isso a ISO/instalação
# dependeria de arquivos soltos em iso-builder/customization/.
CUSTOM_DIR="${REPO_ROOT}/iso-builder/customization"
CALAMARES_DIR="${REPO_ROOT}/iso-builder/config/calamares"

# Touchpad: config Xorg, script e autostart
mkdir -p "${STAGE_DIR}/usr/share/X11/xorg.conf.d" \
         "${STAGE_DIR}/etc/X11/xorg.conf.d" \
         "${STAGE_DIR}/etc/xdg/autostart" \
         "${STAGE_DIR}/usr/bin"
cp -f "${CUSTOM_DIR}/90-touchpad.conf" "${STAGE_DIR}/usr/share/X11/xorg.conf.d/90-touchpad.conf"
cp -f "${CUSTOM_DIR}/90-touchpad.conf" "${STAGE_DIR}/etc/X11/xorg.conf.d/90-touchpad.conf"
cp -f "${CUSTOM_DIR}/reims-touchpad.sh" "${STAGE_DIR}/usr/bin/reims-touchpad"
cp -f "${CUSTOM_DIR}/reims-touchpad.desktop" "${STAGE_DIR}/etc/xdg/autostart/reims-touchpad.desktop"

# Configuração do LXQt (tema escuro Reims)
mkdir -p "${STAGE_DIR}/etc/xdg/lxqt"
cp -f "${CUSTOM_DIR}/lxqt.conf" "${STAGE_DIR}/etc/xdg/lxqt/lxqt.conf"

# Golden Gate helpers and CLI (scripts/golden-gate): installed so a fresh
# Reims Desktop install can build/register a macOS 27 Golden Gate VM.
GOLDEN_DIR="${REPO_ROOT}/scripts/golden-gate"
mkdir -p "${STAGE_DIR}/usr/share/reims-desktop/golden-gate"
for f in linux-kvm.patch liberator-kvm.patch liberator_system.py prepare_opencore.py boot_golden_gate.sh qmp_client.py README.md LIBERATOR-NOTICE.md; do
    cp -f "${GOLDEN_DIR}/${f}" "${STAGE_DIR}/usr/share/reims-desktop/golden-gate/${f}"
done
cp -f "${GOLDEN_DIR}/reims_golden_gate.py" "${STAGE_DIR}/usr/bin/reims-golden-gate"
chmod 755 "${STAGE_DIR}/usr/bin/reims-golden-gate" \
          "${STAGE_DIR}/usr/share/reims-desktop/golden-gate/prepare_opencore.py" \
          "${STAGE_DIR}/usr/share/reims-desktop/golden-gate/boot_golden_gate.sh" \
          "${STAGE_DIR}/usr/share/reims-desktop/golden-gate/qmp_client.py"
chmod 644 "${STAGE_DIR}/usr/share/reims-desktop/golden-gate/linux-kvm.patch" \
          "${STAGE_DIR}/usr/share/reims-desktop/golden-gate/liberator-kvm.patch" \
          "${STAGE_DIR}/usr/share/reims-desktop/golden-gate/liberator_system.py" \
          "${STAGE_DIR}/usr/share/reims-desktop/golden-gate/README.md" \
          "${STAGE_DIR}/usr/share/reims-desktop/golden-gate/LIBERATOR-NOTICE.md"

# Branding do Calamares (dados de identidade visual)
mkdir -p "${STAGE_DIR}/usr/share/calamares/branding/reims"
cp -rf "${CALAMARES_DIR}/branding/reims/." "${STAGE_DIR}/usr/share/calamares/branding/reims/"
cp -f "${CUSTOM_DIR}/reims-logo.png" "${STAGE_DIR}/usr/share/calamares/branding/reims/logo.png"
cp -f "${CUSTOM_DIR}/reims-logo.png" "${STAGE_DIR}/usr/share/calamares/branding/reims/welcome.png"
cp -f "${CUSTOM_DIR}/reims-logo.png" "${STAGE_DIR}/usr/share/calamares/branding/reims/icon.png"

# Garante permissões adequadas
chmod 755 "${STAGE_DIR}/DEBIAN"
chmod 755 "${STAGE_DIR}/DEBIAN/postinst"
if [[ -d "${STAGE_DIR}/usr/bin" ]]; then
    chmod 755 "${STAGE_DIR}/usr/bin/"*
fi
chmod -R 644 "${STAGE_DIR}/etc/modules-load.d/"*
chmod -R 644 "${STAGE_DIR}/etc/udev/rules.d/"*
if [[ -d "${STAGE_DIR}/etc/apt/sources.list.d" ]]; then
    chmod -R 644 "${STAGE_DIR}/etc/apt/sources.list.d/"*
fi
if [[ -d "${STAGE_DIR}/usr/share/keyrings" ]]; then
    chmod -R 644 "${STAGE_DIR}/usr/share/keyrings/"*
fi
if [[ -f "${STAGE_DIR}/etc/sudoers.d/90-reims-vm-mode" ]]; then
    chmod 440 "${STAGE_DIR}/etc/sudoers.d/90-reims-vm-mode"
fi

# Executáveis injetados a partir da customização
chmod 755 "${STAGE_DIR}/usr/bin/reims-touchpad"
chmod 644 "${STAGE_DIR}/usr/share/X11/xorg.conf.d/90-touchpad.conf" \
          "${STAGE_DIR}/etc/X11/xorg.conf.d/90-touchpad.conf" \
          "${STAGE_DIR}/etc/xdg/autostart/reims-touchpad.desktop" \
          "${STAGE_DIR}/etc/xdg/lxqt/lxqt.conf"
# Autostart que marca os atalhos do Desktop como confiáveis (evita o diálogo
# "Execute file" do PCManFM-Qt ao abrir o Control pelo ícone).
chmod 644 "${STAGE_DIR}/etc/xdg/autostart/reims-desktop-trust.desktop" 2>/dev/null || true
# Traz o Control de volta quando a VM solta o teclado (Ctrl+Alt+Super).
chmod 644 "${STAGE_DIR}/etc/xdg/autostart/reims-vm-focus-watch.desktop" 2>/dev/null || true

chmod -R 644 "${STAGE_DIR}/usr/share/calamares/branding/reims/"*

# Aplica a versão no control e gera o pacote
sed -i.bak "s/^Version: .*/Version: ${REIMS_VERSION}/" "${STAGE_DIR}/DEBIAN/control"
rm -f "${STAGE_DIR}/DEBIAN/control.bak"

OUTPUT_DEB="${DIST_DIR}/reims-core_${REIMS_VERSION}_all.deb"
python3 "${SCRIPT_DIR}/make_deb.py" "${STAGE_DIR}" "${OUTPUT_DEB}"

echo "==> Pacote reims-core gerado com sucesso em: ${OUTPUT_DEB}"
