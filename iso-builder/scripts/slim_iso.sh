#!/usr/bin/env bash
# ==============================================================================
# Reims Desktop — Slim/repack do ISO remasterizado (Lubuntu)
#
# O ISO remasterizado do Lubuntu tem ~3,3 GB, acima do limite de 2 GiB por asset
# do GitHub Releases (usado pelo Reims USB Flasher). Este script:
#   - extrai a árvore do ISO e o squashfs;
#   - injeta os ajustes do Reims (contextos do Calamares, marcador do GRUB);
#   - garante /boot/vmlinuz-<ver> (o base do Lubuntu só tem o symlink);
#   - remove peso (snaps, docs/man/locales, headers, caches);
#   - recomprime o squashfs com xz (bcj x86) e remonta um ISO híbrido com uma
#     imagem UEFI FAT de verdade em boot/grub/efi.img.
#
# Uso: sudo ./iso-builder/scripts/slim_iso.sh <iso-entrada> <iso-saida>
# Requer: unsquashfs, mksquashfs, xorriso, grub-mkstandalone, mkfs.vfat, mtools.
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
MODULES_DIR="${REPO_ROOT}/iso-builder/config/calamares/modules"
SCRIPTS_DIR="${REPO_ROOT}/iso-builder/config/calamares/scripts"
BRANDING_DIR="${REPO_ROOT}/iso-builder/config/calamares/branding/reims"
WORK="${WORK:-/var/tmp/reims-slim}"

# Rastreabilidade: qual commit/versão gerou este ISO. O stamp é lido depois por
# verify_iso_commit.sh no workflow do remaster.
REIMS_COMMIT="${REIMS_COMMIT:-$(git -C "${REPO_ROOT}" rev-parse --short=12 HEAD 2>/dev/null || echo unknown)}"
REIMS_VERSION="${REIMS_VERSION:-dev}"
REIMS_VERSION="${REIMS_VERSION#v}"

INPUT_ISO="${1:-}"
OUTPUT_ISO="${2:-}"
# Limite de asset do GitHub Releases. Publicando na VPS (site de downloads) o
# limite não se aplica: rode com MAX_ISO_BYTES=0 para desativar a checagem.
LIMIT_BYTES="${MAX_ISO_BYTES:-2147483648}"  # 2 GiB (limite por asset no GitHub)

die() { echo "ERRO: $*" >&2; exit 1; }

[[ -n "${INPUT_ISO}" && -n "${OUTPUT_ISO}" ]] || die "uso: slim_iso.sh <iso-entrada> <iso-saida>"
[[ -f "${INPUT_ISO}" ]] || die "ISO de entrada não encontrado: ${INPUT_ISO}"
[[ "${EUID}" -eq 0 ]] || die "rode como root (montagem de loop + mksquashfs do rootfs)"
for tool in unsquashfs mksquashfs xorriso grub-mkstandalone mkfs.vfat mmd mcopy; do
    command -v "${tool}" >/dev/null 2>&1 || die "ferramenta ausente: ${tool}"
done

TREE="${WORK}/iso"
ROOTFS="${WORK}/rootfs"
echo "==> Limpando ${WORK}..."
rm -rf "${WORK}"
mkdir -p "${TREE}"

echo "==> Extraindo a árvore do ISO..."
mkdir -p "${WORK}/mnt"
mount -o loop,ro "${INPUT_ISO}" "${WORK}/mnt"
cp -a "${WORK}/mnt/." "${TREE}/"
umount "${WORK}/mnt"
rmdir "${WORK}/mnt"

# Um initrd gigante (ex.: o logo do Reims gravado em todos os frames do Plymouth)
# não cabe na RAM de VMs simples e o boot trava na splash sem mensagem. Falha
# cedo em vez de publicar um ISO que não inicializa.
MAX_INITRD_BYTES="${MAX_INITRD_BYTES:-268435456}"  # 256 MiB
initrd_size="$(stat -c %s "${TREE}/casper/initrd")"
if (( initrd_size > MAX_INITRD_BYTES )); then
    die "casper/initrd tem ${initrd_size} bytes (> ${MAX_INITRD_BYTES}): o boot pode travar por falta de RAM. Reduza os frames do Plymouth."
fi
echo "==> initrd: $(( initrd_size / 1024 / 1024 )) MiB (limite $(( MAX_INITRD_BYTES / 1024 / 1024 )) MiB)"

echo "==> Descompactando filesystem.squashfs..."
unsquashfs -d "${ROOTFS}" "${TREE}/casper/filesystem.squashfs" >/dev/null

echo "==> Gravando stamp de auditoria (REIMS_COMMIT=${REIMS_COMMIT})..."
printf 'REIMS_COMMIT=%s\nREIMS_VERSION=%s\n' "${REIMS_COMMIT}" "${REIMS_VERSION}" \
    > "${ROOTFS}/etc/reims-commit"

echo "==> Injetando ajustes do Reims no rootfs..."
mkdir -p "${ROOTFS}/etc/calamares/modules"
for conf in bootloader.conf before_bootloader_context.conf before_bootloader_mkdirs_context.conf reims_live_cleanup.conf; do
    [[ -f "${MODULES_DIR}/${conf}" ]] && cp -f "${MODULES_DIR}/${conf}" "${ROOTFS}/etc/calamares/modules/${conf}"
done
# Scripts chamados pelos módulos do Calamares (o shellprocess não aceita `$`).
if [[ -d "${SCRIPTS_DIR}" ]]; then
    mkdir -p "${ROOTFS}/usr/local/sbin"
    for hook in "${SCRIPTS_DIR}/"*.sh; do
        [[ -f "${hook}" ]] || continue
        cp -f "${hook}" "${ROOTFS}/usr/local/sbin/$(basename "${hook}" .sh)"
        chmod 0755 "${ROOTFS}/usr/local/sbin/$(basename "${hook}" .sh)"
    done
fi
for branding in "${ROOTFS}/etc/calamares/branding/reims" "${ROOTFS}/etc/calamares/branding/lubuntu"; do
    [[ -d "${branding}" ]] || continue
    [[ -f "${branding}/show.qml" ]] || cp -f "${BRANDING_DIR}/show.qml" "${branding}/show.qml"
done

# Modo não assistido (CI/QA): re-garante os arquivos na ISO final. O remaster
# já os injeta, mas o slim é quem remonta a imagem publicada — repetir aqui
# custa ~10 KB e elimina a chance de a ISO publicada perder o smoke test.
echo "==> Garantindo o modo não assistido (smoke test) na ISO final..."
AI_DIR="${REPO_ROOT}/iso-builder/live/autoinstall"
if [[ -d "${AI_DIR}" ]]; then
    install -d "${ROOTFS}/etc/calamares/auto" "${ROOTFS}/usr/local/sbin"
    for f in settings-auto.conf partition-auto.conf; do
        [[ -f "${AI_DIR}/${f}" ]] || die "modo não assistido incompleto: ${AI_DIR}/${f} ausente"
        install -m 0644 "${AI_DIR}/${f}" "${ROOTFS}/etc/calamares/auto/${f}"
    done
    install -m 0755 "${AI_DIR}/reims-autoinstall.sh" "${ROOTFS}/usr/local/sbin/reims-autoinstall"
    install -m 0755 "${AI_DIR}/reims-vnc-advance" "${ROOTFS}/usr/local/sbin/reims-vnc-advance"
    install -m 0755 "${AI_DIR}/reims-install-verify" "${ROOTFS}/usr/local/sbin/reims-install-verify"
    install -m 0755 "${AI_DIR}/reims-install-verify" "${ROOTFS}/etc/calamares/auto/reims-install-verify"
    install -m 0644 "${AI_DIR}/reims-install-verify.service" \
        "${ROOTFS}/etc/calamares/auto/reims-install-verify.service"
    install -m 0644 "${AI_DIR}/reims-autoinstall.service" \
        "${ROOTFS}/etc/systemd/system/reims-autoinstall.service"
    ln -sf /etc/systemd/system/reims-autoinstall.service \
        "${ROOTFS}/etc/systemd/system/multi-user.target.wants/reims-autoinstall.service"
else
    die "modo não assistido ausente: ${AI_DIR}"
fi

echo "==> Garantindo o kernel em /boot..."
KERNEL_VER="$(ls -1 "${ROOTFS}/lib/modules" 2>/dev/null | sort -V | tail -n 1 || true)"
if [[ -n "${KERNEL_VER}" && ! -f "${ROOTFS}/boot/vmlinuz-${KERNEL_VER}" && -f "${TREE}/casper/vmlinuz" ]]; then
    cp -f "${TREE}/casper/vmlinuz" "${ROOTFS}/boot/vmlinuz-${KERNEL_VER}"
    echo "    /boot/vmlinuz-${KERNEL_VER} copiado do casper"
fi

echo "==> Removendo peso..."
rm -rf "${ROOTFS}"/var/lib/snapd/snaps/* "${ROOTFS}"/var/lib/snapd/cache/* \
       "${ROOTFS}"/var/lib/snapd/seed "${ROOTFS}"/var/lib/snapd/assertions \
       "${ROOTFS}"/usr/src/* "${ROOTFS}"/usr/share/doc/* "${ROOTFS}"/usr/share/man/* \
       "${ROOTFS}"/usr/share/info/* "${ROOTFS}"/usr/share/help \
       "${ROOTFS}"/var/cache/apt/archives/* "${ROOTFS}"/var/lib/apt/lists/* \
       "${ROOTFS}"/var/log/* "${ROOTFS}"/tmp/* "${ROOTFS}"/root/.cache \
       "${ROOTFS}"/usr/share/swcatalog "${ROOTFS}"/var/lib/swcatalog \
       "${ROOTFS}"/usr/share/app-info "${ROOTFS}"/var/cache/app-info 2>/dev/null || true
find "${ROOTFS}/usr/share/locale" -mindepth 1 -maxdepth 1 \
     ! -name 'pt*' ! -name 'en*' ! -name 'es*' -exec rm -rf {} + 2>/dev/null || true

echo "==> GRUB: boot=casper, serial e marcador..."
# A ORDEM importa e já foi corrigida uma vez: o kernel dá /dev/console ao
# ÚLTIMO `console=`, não ao primeiro. Com `console=tty0 console=ttyS0` o
# /dev/console virava o serial, e a sessão live normal (getty, mensagens na
# tela) mudava de canal — justamente o que não pode acontecer. Com o serial
# PRIMEIRO e `tty0` por ÚLTIMO, /dev/console continua sendo o VGA e o serial
# recebe uma cópia do log do kernel de qualquer forma (verificado: ~458 linhas
# de boot chegam ao `-serial file:...`).
#
# Nada de `console=ttyS0` aqui: verificado na VM com a ISO real que um console
# serial na cmdline faz o Plymouth NÃO assumir a tela — o boot mostra o texto do
# systemd em vez da splash. O harness continua lendo o serial porque o guest
# escreve direto em /dev/ttyS0 (reims-autoinstall e reims-install-verify).
SERIAL_CONSOLE="systemd.show_status=0"
for cfg in "${TREE}/boot/grub/grub.cfg" "${TREE}/boot/grub/loopback.cfg"; do
    [[ -f "${cfg}" ]] || continue
    # Um token por vez, cada um só se faltar: reaplicar é seguro e nunca duplica.
    if ! grep -q "boot=casper" "${cfg}"; then
        sed -i -E 's#(linux[[:space:]]+/casper/vmlinuz)([[:space:]]+)#\1 boot=casper\2#' "${cfg}"
    fi
    if ! grep -q "systemd.show_status=0" "${cfg}"; then
        sed -i -E "s#^(.*linux[[:space:]]+/casper/vmlinuz)#\1 ${SERIAL_CONSOLE}#" "${cfg}"
    fi
done
mkdir -p "${TREE}/.disk"
printf 'reims-iso:lubuntu-remaster\n' > "${TREE}/.disk/reims-iso.marker"
printf 'REIMS_COMMIT=%s\nREIMS_VERSION=%s\n' "${REIMS_COMMIT}" "${REIMS_VERSION}" \
    > "${TREE}/.disk/reims-commit"

echo "==> Gerando boot/grub/efi.img (UEFI)..."
cat > "${WORK}/efi-grub.cfg" <<'CFG'
search --no-floppy --set=root --file /.disk/reims-iso.marker
set prefix=($root)/boot/grub
configfile $prefix/grub.cfg
CFG
grub-mkstandalone -O x86_64-efi -o "${WORK}/grubx64.efi" \
    --modules="part_gpt part_msdos fat iso9660 linux normal gzio boot all_video gfxterm echo search search_fs_file" \
    --themes= --fonts= --locales= \
    "boot/grub/grub.cfg=${WORK}/efi-grub.cfg"
rm -f "${TREE}/boot/grub/efi.img"
dd if=/dev/zero of="${TREE}/boot/grub/efi.img" bs=1M count=16 status=none
mkfs.vfat -n REIMS_EFI "${TREE}/boot/grub/efi.img" >/dev/null
mmd -i "${TREE}/boot/grub/efi.img" ::EFI ::EFI/BOOT
mcopy -i "${TREE}/boot/grub/efi.img" "${WORK}/grubx64.efi" ::/EFI/BOOT/BOOTX64.EFI

echo "==> Recomprimindo squashfs com xz (pode levar alguns minutos)..."
# filesystem.size = tamanho descomprimido (informação do casper), medido ANTES de
# descartar o rootfs.
du -sx --block-size=1 "${ROOTFS}" | cut -f1 > "${TREE}/casper/filesystem.size"
rm -f "${TREE}/casper/filesystem.squashfs"
mksquashfs "${ROOTFS}" "${TREE}/casper/filesystem.squashfs" \
    -comp xz -Xbcj x86 -b 1M -noappend -processors "$(nproc)" | tail -1
rm -rf "${ROOTFS}"

echo "==> Regenerando md5sum.txt..."
( cd "${TREE}" && find . -type f ! -name md5sum.txt -print0 | xargs -0 md5sum > md5sum.txt )

echo "==> Remontando o ISO híbrido..."
mkdir -p "$(dirname "${OUTPUT_ISO}")"
rm -f "${OUTPUT_ISO}"
xorriso -as mkisofs \
    -iso-level 3 -r -V "REIMS_OS" \
    -b boot/grub/i386-pc/eltorito.img -c boot.catalog \
    -no-emul-boot -boot-load-size 4 -boot-info-table --grub2-boot-info \
    -eltorito-alt-boot -e boot/grub/efi.img -no-emul-boot \
    -isohybrid-gpt-basdat \
    -o "${OUTPUT_ISO}" "${TREE}" >/dev/null

SIZE=$(stat -c %s "${OUTPUT_ISO}")
echo "==> ISO: ${OUTPUT_ISO} (${SIZE} bytes)"
if [[ "${LIMIT_BYTES}" -gt 0 && "${SIZE}" -ge "${LIMIT_BYTES}" ]]; then
    die "ISO acima de $(( LIMIT_BYTES / 1024 / 1024 )) MiB (${SIZE} bytes). Remova mais conteúdo, publique na VPS (MAX_ISO_BYTES=0) ou aumente MAX_ISO_BYTES."
fi
sha256sum "${OUTPUT_ISO}"
echo "==> Pronto."
