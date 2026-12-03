#!/usr/bin/env bash
# ==============================================================================
# Reims Desktop ISO Builder
# Script automatizado para geração da imagem ISO do Reims Desktop (Ubuntu 24.04 LTS)
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
CONFIG_DIR="${REPO_ROOT}/iso-builder/config"
DIST_DIR="${REPO_ROOT}/dist"
BUILD_DIR="${REPO_ROOT}/build/iso-build"
ISO_OUTPUT_DIR="${REPO_ROOT}/dist/iso"

DRY_RUN=false
UBUNTU_RELEASE="noble"
UBUNTU_MIRROR="http://archive.ubuntu.com/ubuntu/"
# Commit de auditoria embutido na ISO (REIMS_COMMIT stamp). Determinado no
# checkout atual, com fallback para o que o CI expuser.
REIMS_COMMIT="${REIMS_COMMIT:-}"
if [[ -z "${REIMS_COMMIT}" ]] && command -v git >/dev/null 2>&1; then
    REIMS_COMMIT="$(git -C "${REPO_ROOT}" rev-parse --short=12 HEAD 2>/dev/null || true)"
fi
REIMS_COMMIT="${REIMS_COMMIT:-unknown}"
# Versão dos pacotes Reims embutidos na ISO (sobrescrevível no CI).
REIMS_VERSION="${REIMS_VERSION:-0.1.0}"

for arg in "$@"; do
    case "${arg}" in
        --dry-run)
            DRY_RUN=true
            ;;
        *)
            ;;
    esac
done

echo "=================================================================="
echo "          Reims Desktop: Pipeline de Construção de Imagem ISO           "
echo "=================================================================="

# 1. Validação de Arquivos de Configuração
echo "==> Verificando arquivos de configuração..."
if [[ ! -f "${CONFIG_DIR}/packages.list" ]]; then
    echo "ERRO: Lista de pacotes ${CONFIG_DIR}/packages.list não encontrada!" >&2
    exit 1
fi

if [[ ! -f "${CONFIG_DIR}/calamares/settings.conf" ]]; then
    echo "ERRO: Configuração do Calamares não encontrada!" >&2
    exit 1
fi

# 2. Verifica (e, no build real, garante) os pacotes Reims (.deb)
# O DRY-RUN é só validação: nunca compila. Antes ele chamava build_all.sh
# quando dist/ estava vazio, e num runner Linux isso disparava o build upstream
# do reims-vgpu (clone + QEMU, ~15 min) só para validar configuração.
echo "==> Verificando pacotes .deb do Reims Desktop..."
packages_present=true
for pkg in reims-core reims-gui reims-web; do
    if ! compgen -G "${DIST_DIR}/${pkg}_*.deb" >/dev/null; then
        packages_present=false
    fi
done

if [[ "${DRY_RUN}" == "true" ]]; then
    echo ""
    echo "==> [MODO SIMULAÇÃO / DRY-RUN ATIVO]"
    echo "✓ Lista de pacotes verificada com sucesso ($(grep -vc '^#' "${CONFIG_DIR}/packages.list" | tr -d ' ') pacotes)."
    echo "✓ Configurações do Calamares e temas validados."
    echo "✓ Customização (wallpaper, GRUB, LXQt, touchpad, Calamares) validada:"
    "${SCRIPT_DIR}/apply_customization.sh" --dry-run | sed 's/^/    /'
    if [[ "${packages_present}" == "true" ]]; then
        echo "✓ Pacotes Debian presentes:"
        ls -lh "${DIST_DIR}"/*.deb
    else
        echo "✓ Pacotes Debian ausentes em ${DIST_DIR}: um build real compilaria"
        echo "    reims-core, reims-gui, reims-web (build_all.sh) antes do debootstrap."
    fi
    echo "✓ Commit de auditoria embutido na ISO: ${REIMS_COMMIT} (REIMS_COMMIT)"
    echo "✓ Validação do pipeline de ISO concluída com 100% de sucesso!"
    exit 0
fi

if [[ "${packages_present}" != "true" ]]; then
    echo "==> Compilando pacotes Debian..."
    "${REPO_ROOT}/packaging/scripts/build_all.sh"
fi

# 3. Execução Real do Build (Requer Linux e privilégios de root)
if [[ "$(uname -s)" != "Linux" ]]; then
    echo "ERRO: A compilação completa da ISO requer um ambiente Linux com debootstrap e xorriso." >&2
    echo "Dica: Em sistemas de desenvolvimento ou macOS, utilize --dry-run para validação." >&2
    exit 1
fi

if [[ "${EUID}" -ne 0 ]]; then
    echo "ERRO: A criação da imagem ISO requer privilégios de root (sudo)." >&2
    exit 1
fi

echo "==> Iniciando debootstrap para Ubuntu ${UBUNTU_RELEASE}..."
# Rebuilds must start from an empty directory: debootstrap fails with
# "Tried to extract package, but tar failed" when the chroot already exists.
rm -rf "${BUILD_DIR}"
mkdir -p "${BUILD_DIR}/chroot" "${ISO_OUTPUT_DIR}"
debootstrap --arch=amd64 "${UBUNTU_RELEASE}" "${BUILD_DIR}/chroot" "${UBUNTU_MIRROR}"

echo "==> Configurando chroot e instalando pacotes base..."
mount --bind /dev "${BUILD_DIR}/chroot/dev"
mount --bind /proc "${BUILD_DIR}/chroot/proc"
mount --bind /sys "${BUILD_DIR}/chroot/sys"

# Copia pacotes .deb para dentro do chroot
mkdir -p "${BUILD_DIR}/chroot/tmp/reims-debs"
cp "${DIST_DIR}"/*.deb "${BUILD_DIR}/chroot/tmp/reims-debs/"

# Script interno de provisionamento do chroot
cat << 'EOF' > "${BUILD_DIR}/chroot/tmp/setup.sh"
#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

# Atualiza repositórios com main, restricted, universe
cat << 'REPO' > /etc/apt/sources.list
deb http://archive.ubuntu.com/ubuntu/ noble main restricted universe multiverse
deb http://archive.ubuntu.com/ubuntu/ noble-updates main restricted universe multiverse
deb http://security.ubuntu.com/ubuntu/ noble-security main restricted universe multiverse
REPO

apt-get update
# Instala pacotes do repositório
grep -v '^#' /tmp/packages.list | xargs apt-get install -y --no-install-recommends

# Instala pacotes do Reims Desktop
dpkg -i /tmp/reims-debs/*.deb || apt-get install -f -y

# Criação do usuário live padrão
useradd -m -s /bin/bash -G sudo,kvm,render,video reims
echo "reims:reims" | chpasswd
echo "reims ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/reims-live
chmod 0440 /etc/sudoers.d/reims-live

# Limpeza
apt-get clean
rm -rf /tmp/*
EOF

cp "${CONFIG_DIR}/packages.list" "${BUILD_DIR}/chroot/tmp/packages.list"
chmod +x "${BUILD_DIR}/chroot/tmp/setup.sh"
chroot "${BUILD_DIR}/chroot" /tmp/setup.sh

# Desmonta sistemas de arquivos do chroot
umount "${BUILD_DIR}/chroot/sys"
umount "${BUILD_DIR}/chroot/proc"
umount "${BUILD_DIR}/chroot/dev"

# Aplica a customização (branding) ao rootfs antes de compactar o SquashFS.
# Sem isso a imagem sairia com a identidade padrão do Ubuntu.
echo "==> Aplicando customização do Reims Desktop ao rootfs..."
"${SCRIPT_DIR}/apply_customization.sh" "${BUILD_DIR}/chroot"

# Stamp de auditoria: qual commit gerou esta ISO.
echo "==> Gravando stamp de auditoria REIMS_COMMIT=${REIMS_COMMIT}..."
mkdir -p "${BUILD_DIR}/chroot/etc"
printf 'REIMS_COMMIT=%s\nREIMS_VERSION=%s\n' "${REIMS_COMMIT}" "${REIMS_VERSION:-0.1.0}" \
    > "${BUILD_DIR}/chroot/etc/reims-commit"

echo "==> Gerando imagem SquashFS compactada com zstd..."
mkdir -p "${BUILD_DIR}/image/casper"
mksquashfs "${BUILD_DIR}/chroot" "${BUILD_DIR}/image/casper/filesystem.squashfs" -comp zstd -Xcompression-level 15

# Monta a árvore de boot: kernel/initrd para o casper, isolinux (BIOS) e
# grub standalone com efi.img (UEFI)
echo "==> Preparando árvore de boot da ISO (BIOS + UEFI)..."
KERNEL="$(ls -1 "${BUILD_DIR}/chroot/boot/vmlinuz-"* 2>/dev/null | sort -V | tail -n 1)"
INITRD="$(ls -1 "${BUILD_DIR}/chroot/boot/initrd.img-"* 2>/dev/null | sort -V | tail -n 1)"
if [[ -z "${KERNEL}" || -z "${INITRD}" ]]; then
    echo "ERRO: kernel/initrd não encontrados no chroot." >&2
    exit 1
fi
cp "${KERNEL}" "${BUILD_DIR}/image/casper/vmlinuz"
cp "${INITRD}" "${BUILD_DIR}/image/casper/initrd"

# Aplica o tema do GRUB e entradas de boot na árvore da ISO.
echo "==> Aplicando customização à árvore de boot da ISO..."
mkdir -p "${BUILD_DIR}/image/.disk"
"${SCRIPT_DIR}/apply_customization.sh" "${BUILD_DIR}/chroot" "${BUILD_DIR}/image"

mkdir -p "${BUILD_DIR}/image/isolinux" "${BUILD_DIR}/image/boot/grub" "${BUILD_DIR}/image/.disk"

# Stamp de auditoria também na árvore da ISO (legível sem descompactar o squashfs).
# Precisa vir DEPOIS do mkdir de .disk acima: gravar antes falhava com
# "No such file or directory" e abortava o build (visto no CI).
printf 'REIMS_COMMIT=%s\nREIMS_VERSION=%s\n' "${REIMS_COMMIT}" "${REIMS_VERSION}" \
    > "${BUILD_DIR}/image/.disk/reims-commit"
# Marcador exclusivo deste ISO. O GRUB usa este arquivo (e não /casper/vmlinuz) para
# achar a raiz: um disco interno com outra instalação também pode ter /casper/vmlinuz,
# e o `search` escolheria o disco errado (já aconteceu: o live bootava do /dev/sda1).
printf 'reims-iso:%s\n' "${REIMS_COMMIT}" > "${BUILD_DIR}/image/.disk/reims-iso.marker"
cp "${BUILD_DIR}/chroot/usr/lib/ISOLINUX/isolinux.bin" "${BUILD_DIR}/image/isolinux/"
cp "${BUILD_DIR}/chroot/usr/lib/syslinux/modules/bios/ldlinux.c32" "${BUILD_DIR}/image/isolinux/"
echo "Reims Desktop 24.04 LTS (${UBUNTU_RELEASE})" > "${BUILD_DIR}/image/.disk/info"
echo "REIMS_COMMIT=${REIMS_COMMIT}" >> "${BUILD_DIR}/image/.disk/info"

cat << 'EOF' > "${BUILD_DIR}/image/isolinux/isolinux.cfg"
DEFAULT linux
TIMEOUT 30
LABEL linux
  KERNEL /casper/vmlinuz
  APPEND initrd=/casper/initrd boot=casper quiet splash ---
EOF

# Injeta o stamp de commit na entrada de boot da ISO (auditoria sem montar squashfs)
cat << EOF > "${BUILD_DIR}/image/boot/grub/grub.cfg"
set default=0
set timeout=5
menuentry "Reims Desktop 24.04 (commit ${REIMS_COMMIT})" {
  search --no-floppy --set=root --file /.disk/reims-iso.marker
  linux /casper/vmlinuz boot=casper quiet splash ---
  initrd /casper/initrd
}
EOF

grub-mkstandalone -O x86_64-efi \
    -o "${BUILD_DIR}/image/boot/grub/grubx64.efi" \
    --modules="part_gpt part_msdos fat iso9660 linux normal gzio boot all_video gfxterm echo search search_fs_file" \
    --themes= --fonts= --locales= \
    "boot/grub/grub.cfg=${BUILD_DIR}/image/boot/grub/grub.cfg" \
    || { echo "ERRO: grub-mkstandalone falhou." >&2; exit 1; }

dd if=/dev/zero of="${BUILD_DIR}/image/boot/grub/efi.img" bs=1M count=8 status=none
mkfs.vfat -n REIMS_EFI "${BUILD_DIR}/image/boot/grub/efi.img" >/dev/null
mmd -i "${BUILD_DIR}/image/boot/grub/efi.img" ::EFI ::EFI/BOOT
mcopy -i "${BUILD_DIR}/image/boot/grub/efi.img" \
    "${BUILD_DIR}/image/boot/grub/grubx64.efi" ::/EFI/BOOT/BOOTX64.EFI

echo "==> Gerando ISO Híbrida UEFI/BIOS..."
xorriso -as mkisofs \
    -r -V "REIMS_OS_2404" \
    -b isolinux/isolinux.bin \
    -c isolinux/boot.cat \
    -no-emul-boot -boot-load-size 4 -boot-info-table \
    -eltorito-alt-boot \
    -e boot/grub/efi.img \
    -no-emul-boot -isohybrid-gpt-basdat \
    -o "${ISO_OUTPUT_DIR}/reims-os-24.04-amd64.iso" \
    "${BUILD_DIR}/image"

echo "==> ISO gerada com sucesso em: ${ISO_OUTPUT_DIR}/reims-os-24.04-amd64.iso"
