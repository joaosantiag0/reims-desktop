#!/usr/bin/env bash
# ==============================================================================
# Reims Desktop: instalação não assistida (CI / QA)
#
# Executado na sessão live do ISO quando o kernel recebe
# `reims.autoinstall=1`. Sem esse parâmetro nada roda e a instalação normal
# (prompt gráfico + Calamares assistido) fica exatamente como antes.
#
# Parâmetros do kernel:
#   reims.autoinstall=1                     liga o modo não assistido
#   reims.autoinstall.disk=/dev/vda         disco alvo (padrão: /dev/vda)
#   reims.autoinstall.user=reims            usuário criado no sistema instalado
#   reims.autoinstall.password=reims        senha desse usuário
#   reims.autoinstall.hostname=reims-smoke  hostname do sistema instalado
#
# Por que existe: nenhum pipeline testava uma instalação real. O bug de
# instalação offline (apt no passo do bootloader, corrigido em 4c7cd7d) só
# apareceu num notebook sem rede. O smoke test de CI precisa reproduzir esse
# cenário — Calamares de verdade, disco vazio, SEM rede.
#
# Como o Calamares avança sem ninguém clicar:
#   o Lubuntu 24.04 embarca Calamares 3.3.5, que NÃO tem `autoProceed`
#   (chegou na 3.3.6). O que existe é a pré-seleção de partição
#   (`initialPartitioningChoice: erase`), aplicada sozinha ao construir a
#   página. Falta apenas um "Next". Em vez de X/xdotool, o Calamares roda com
#   o plugin de plataforma VNC do Qt (headless, sem X) e o harness envia uma
#   tecla Enter pelo protocolo RFB. `disable-cancel: true` impede que Enter
#   cancele a instalação e `quit-at-end: true` faz o processo terminar com 0.
#
# O que este script garante no sistema instalado (só no modo de teste):
#   - usuário/senha do smoke test;
#   - console serial ligado no GRUB, para o verificador falar com o harness;
#   - o unit `reims-install-verify`, que roda no PRIMEIRO boot do disco
#     instalado (sem a ISO) e reporta GRUB/EFI/kernel/pacotes/binário Qt
#     pelo console serial.
# ==============================================================================
set -euo pipefail

RUN_DIR="/run/reims-autoinstall"
MARKER_OK="REIMS-AUTOINSTALL-OK"
MARKER_FAIL="REIMS-AUTOINSTALL-FAIL"
CONSOLE="/dev/console"
VNC_PORT="5901"

mkdir -p "${RUN_DIR}"

log() {
    printf '[reims-autoinstall] %s\n' "$*" | tee -a "${RUN_DIR}/autoinstall.log" "${CONSOLE}" 2>/dev/null \
        || printf '[reims-autoinstall] %s\n' "$*"
}

die() {
    log "FALHA: $*"
    printf '%s: %s\n' "${MARKER_FAIL}" "$*" | tee -a "${CONSOLE}" 2>/dev/null || true
    sync
    poweroff -f || true
    exit 1
}

kernel_param() {
    # Com sufixo vazio o padrão seria `reims.autoinstall.=` (ponto antes do `=`),
    # que nunca casa com `reims.autoinstall=1`. Monta a chave à parte.
    local key="reims.autoinstall"
    [[ -n "${1:-}" ]] && key="${key}.$1"
    tr ' ' '\n' < /proc/cmdline | sed -n "s/^${key}=//p" | tail -n 1
}

# Dois canais para ligar o modo de teste:
#   1. `reims.autoinstall=1` no kernel (útil para depurar na mão);
#   2. QEMU fw_cfg `opt/reims/autoinstall` (usado pelo smoke test de CI, porque
#      a ISO inicia pelo próprio GRUB e não recebe parâmetros do hypervisor).
# Uma máquina real não tem nenhum dos dois, então nada roda por acidente.
fw_cfg_param() {
    local node="/sys/firmware/qemu_fw_cfg/by_name/opt/reims/$1/raw"
    [[ -r "${node}" ]] || return 0
    tr -d '\0' < "${node}"
}

requested="$(kernel_param "")"
[[ -n "${requested}" ]] || requested="$(fw_cfg_param autoinstall)"
if [[ "${requested}" != "1" ]]; then
    log "sem reims.autoinstall=1 (kernel ou fw_cfg); saindo sem instalar."
    exit 0
fi

DISK="$(kernel_param disk)"; DISK="${DISK:-$(fw_cfg_param disk)}"; DISK="${DISK:-/dev/vda}"
USER_NAME="$(kernel_param user)"; USER_NAME="${USER_NAME:-$(fw_cfg_param user)}"; USER_NAME="${USER_NAME:-reims}"
USER_PASS="$(kernel_param password)"; USER_PASS="${USER_PASS:-$(fw_cfg_param password)}"; USER_PASS="${USER_PASS:-reims}"
TARGET_HOSTNAME="$(kernel_param hostname)"; TARGET_HOSTNAME="${TARGET_HOSTNAME:-$(fw_cfg_param hostname)}"
TARGET_HOSTNAME="${TARGET_HOSTNAME:-reims-smoke}"

log "instalação não assistida: disco=${DISK} usuário=${USER_NAME} host=${TARGET_HOSTNAME}"
[[ -b "${DISK}" ]] || die "disco alvo ${DISK} não existe (devices: $(lsblk -dnpo NAME | tr '\n' ' '))"
[[ -f /etc/calamares/auto/settings-auto.conf ]] \
    || die "/etc/calamares/auto/settings-auto.conf ausente no ISO"
[[ -f /etc/calamares/auto/partition-auto.conf ]] \
    || die "/etc/calamares/auto/partition-auto.conf ausente no ISO"

# `calamares -c DIR` exige um diretório completo (settings + branding + modules).
cp -a /etc/calamares/. "${RUN_DIR}/calamares/"
cp -f "${RUN_DIR}/calamares/auto/settings-auto.conf" "${RUN_DIR}/calamares/settings.conf"
cp -f "${RUN_DIR}/calamares/auto/partition-auto.conf" "${RUN_DIR}/calamares/modules/partition.conf"
rm -rf "${RUN_DIR}/calamares/auto"

# Headless: plugin VNC do Qt5 (já vem com o libqt5gui5), sem X nem WM. O
# harness conecta em :5901 e manda Enter. Não mexer em
# QT_QPA_PLATFORM_PLUGIN_PATH: o plugin está no caminho padrão do Qt e uma
# variável vazia pode ser interpretada como "procure no diretório atual".
export QT_QPA_PLATFORM="vnc:port=${VNC_PORT}"
export DEBIAN_FRONTEND=noninteractive
export LC_ALL=C.UTF-8

collect_calamares_log() {
    local src
    for src in /root/.cache/calamares/session.log /home/*/.cache/calamares/session.log; do
        [[ -f "${src}" ]] || continue
        cp -f "${src}" "${RUN_DIR}/calamares-session.log" 2>/dev/null || true
        log "---- últimas 60 linhas de ${src} ----"
        { tail -n 60 "${src}" | tee -a "${CONSOLE}"; } 2>/dev/null || tail -n 60 "${src}"
        return 0
    done
    log "nenhum session.log do Calamares encontrado"
}

log "iniciando Calamares (VNC :${VNC_PORT}, -c ${RUN_DIR}/calamares)"
set +e
calamares -d -c "${RUN_DIR}/calamares" >>"${RUN_DIR}/calamares-stdout.log" 2>&1
CALAMARES_RC=$?
set -e
log "Calamares terminou com código ${CALAMARES_RC}"
if [[ "${CALAMARES_RC}" -ne 0 ]]; then
    collect_calamares_log
    die "Calamares retornou ${CALAMARES_RC} (instalação não concluída)"
fi

# A raiz instalada é a maior partição ext4 do disco alvo.
TARGET_ROOT="$(lsblk -lnpo NAME,FSTYPE,SIZE "${DISK}" 2>/dev/null \
    | awk '$2 == "ext4" { print $3, $1 }' | sort -h | tail -n 1 | awk '{ print $2 }')"
[[ -n "${TARGET_ROOT}" ]] || die "nenhuma partição ext4 encontrada em ${DISK} após a instalação"
log "sistema instalado em ${TARGET_ROOT}"

TARGET_MNT="$(mktemp -d)"
cleanup_target() {
    umount -R "${TARGET_MNT}" 2>/dev/null || true
    rmdir "${TARGET_MNT}" 2>/dev/null || true
}
trap cleanup_target EXIT

mount "${TARGET_ROOT}" "${TARGET_MNT}" || die "não foi possível montar ${TARGET_ROOT}"
[[ -f "${TARGET_MNT}/etc/os-release" ]] || die "${TARGET_ROOT} não parece um sistema instalado"

# O ESP é necessário para o verificador conferir grubx64.efi/BOOTX64.EFI.
EFI_PART="$(lsblk -lnpo NAME,FSTYPE "${DISK}" 2>/dev/null | awk '$2 == "vfat" { print $1; exit }')"
if [[ -n "${EFI_PART}" ]]; then
    mkdir -p "${TARGET_MNT}/boot/efi"
    mount "${EFI_PART}" "${TARGET_MNT}/boot/efi" || log "aviso: não foi possível montar ${EFI_PART}"
fi

for pseudo in dev dev/pts proc sys run; do
    mkdir -p "${TARGET_MNT}/${pseudo}"
    mount --bind "/${pseudo}" "${TARGET_MNT}/${pseudo}" 2>/dev/null || true
done

if ! chroot "${TARGET_MNT}" id "${USER_NAME}" >/dev/null 2>&1; then
    chroot "${TARGET_MNT}" useradd -m -U -s /bin/bash \
        -G sudo,adm,users "${USER_NAME}" || die "useradd falhou"
fi
printf '%s:%s\n' "${USER_NAME}" "${USER_PASS}" | chroot "${TARGET_MNT}" chpasswd \
    || die "chpasswd falhou"
printf '%s\n' "${TARGET_HOSTNAME}" > "${TARGET_MNT}/etc/hostname"
sed -i "s/127\.0\.1\.1.*/127.0.1.1\t${TARGET_HOSTNAME}/" "${TARGET_MNT}/etc/hosts" 2>/dev/null || true

# Console serial no GRUB do sistema instalado: sem isso o verificador não tem
# como devolver o resultado para o harness (não há rede na VM).
# Cada token é garantido separadamente: se o base já tiver console=ttyS0 (por
# exemplo numa futura ISO), `reims.verify=1` ainda precisa ser adicionado.
if [[ -f "${TARGET_MNT}/etc/default/grub" ]]; then
    GRUB_DEFAULT_FILE="${TARGET_MNT}/etc/default/grub"
    need_console=0
    grep -q "console=ttyS0" "${GRUB_DEFAULT_FILE}" || need_console=1
    grep -q "reims.verify=1" "${GRUB_DEFAULT_FILE}" || need_console=1
    if [[ "${need_console}" -eq 1 ]]; then
        extra=" console=ttyS0,115200 systemd.show_status=1"
        grep -q "console=ttyS0" "${GRUB_DEFAULT_FILE}" && extra=" systemd.show_status=1"
        grep -q "reims.verify=1" "${GRUB_DEFAULT_FILE}" || extra="${extra} reims.verify=1"
        sed -i "s/^GRUB_CMDLINE_LINUX_DEFAULT=\"\(.*\)\"/GRUB_CMDLINE_LINUX_DEFAULT=\"\1${extra}\"/" \
            "${GRUB_DEFAULT_FILE}" || log "aviso: não foi possível editar GRUB_CMDLINE_LINUX_DEFAULT"
    fi
    chroot "${TARGET_MNT}" update-grub >/dev/null 2>&1 || log "aviso: update-grub falhou"
fi

# Instala e habilita o verificador do primeiro boot.
install -D -m 0755 /etc/calamares/auto/reims-install-verify \
    "${TARGET_MNT}/usr/local/sbin/reims-install-verify" 2>/dev/null \
    || { cp -f /etc/calamares/auto/reims-install-verify "${TARGET_MNT}/usr/local/sbin/reims-install-verify"
         chmod 0755 "${TARGET_MNT}/usr/local/sbin/reims-install-verify"; }
cp -f /etc/calamares/auto/reims-install-verify.service \
    "${TARGET_MNT}/etc/systemd/system/reims-install-verify.service"
chroot "${TARGET_MNT}" systemctl enable reims-install-verify.service >/dev/null 2>&1 \
    || ln -sf /etc/systemd/system/reims-install-verify.service \
        "${TARGET_MNT}/etc/systemd/system/multi-user.target.wants/reims-install-verify.service"

# Prova de instalação offline, usada pelo verificador. Só existe se o
# unpackfs rodou de fato.
printf 'REIMS_AUTOINSTALL=1\nREIMS_AUTOINSTALL_OFFLINE=1\n' > "${TARGET_MNT}/etc/reims-autoinstall"

umount -R "${TARGET_MNT}" 2>/dev/null || true
trap - EXIT
rmdir "${TARGET_MNT}" 2>/dev/null || true

log "instalação concluída"
printf '%s\n' "${MARKER_OK}" | tee -a "${CONSOLE}" 2>/dev/null || true
sync
poweroff -f || true
