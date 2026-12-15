#!/usr/bin/env bash
# ==============================================================================
# Reims Desktop: instalação não assistida (CI / QA)
#
# Executado na sessão live do ISO SOMENTE quando o hypervisor passa
# `opt/reims/autoinstall=1` por QEMU fw_cfg. Sem esse canal nada roda e a
# instalação normal (prompt gráfico + Calamares assistido) fica como era.
#
# Não existe gatilho por linha de comando do kernel: `reims.autoinstall=1`
# podia ser digitado por qualquer usuário no GRUB (tecla `e`) e transformar
# uma ISO de produção num wipe automático. fw_cfg só existe em QEMU.
#
# Parâmetros (todos por fw_cfg, `opt/reims/<nome>`):
#   autoinstall=1        liga o modo não assistido (obrigatório)
#   disk=/dev/vda        disco alvo; precisa ser o ÚNICO disco e estar vazio
#   user=reims           usuário criado no sistema instalado
#   password=<senha>     senha desse usuário (obrigatória, >= 8, não padrão)
#   hostname=reims-smoke hostname do sistema instalado
#
# Por que existe: nenhum pipeline testava uma instalação real. O bug de
# instalação offline (apt no passo do bootloader, corrigido em 4c7cd7d) só
# apareceu num notebook sem rede. O smoke test de CI precisa reproduzir esse
# cenário — Calamares de verdade, disco vazio, SEM rede.
#
# Por que é seguro apesar de apagar um disco:
#   - só ativa por fw_cfg (impossível numa máquina real, sem QEMU);
#   - exige senha não padrão (nunca há usuário de CI com senha conhecida);
#   - exige exatamente um disco, que seja o informado, e que esteja vazio —
#     o Calamares não tem allowlist de dispositivo, então essa é a única forma
#     de garantir que `erase` não apaga outro disco.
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

# --------------------------------------------------------------------------- #
# Saída: console gráfico + SERIAL, sempre.
# --------------------------------------------------------------------------- #
# Na sessão live, /dev/console é o console VGA do GRUB. O harness de CI só lê o
# log serial do QEMU (-serial file:...), então escrever apenas em /dev/console
# deixava o harness cego: nem REIMS-AUTOINSTALL-OK nem FAIL chegavam ao arquivo.
# Foi exatamente isso na segunda build nightly — a VM saiu aos 67s e o log
# serial tinha só a saída do OVMF, sem uma pista sequer do motivo.
#
# A saída serial é uma ADIÇÃO: /dev/console continua recebendo tudo, para a
# sessão live normal (usuário na tela) não mudar em nada.
SERIAL=""
for candidate in /dev/ttyS0 /dev/ttyS1; do
    if [[ -w "${candidate}" ]]; then
        SERIAL="${candidate}"
        break
    fi
done

# Sinks de log: arquivo sempre; console e serial quando existirem/forem
# graváveis. Redirecionar por sink (em vez de tee) evita que um device ausente
# derrube o script sob `set -e`.
SINKS=("${RUN_DIR}/autoinstall.log")
[[ -w "${CONSOLE}" ]] && SINKS+=("${CONSOLE}")
[[ -n "${SERIAL}" ]] && SINKS+=("${SERIAL}")

# Escreve uma linha em todos os sinks, e também no stdout (vai para o journal,
# que o unit manda para journal+console).
emit() {
    printf '%s\n' "$*"
    local sink
    for sink in "${SINKS[@]}"; do
        printf '%s\n' "$*" >>"${sink}" 2>/dev/null || true
    done
}

log() { emit "[reims-autoinstall] $*"; }

die() {
    # O motivo precisa estar no serial ANTES do poweroff -f: depois do desligue
    # não há mais como ler nada. sync garante que o dado saia do buffer.
    log "FALHA: $*"
    emit "${MARKER_FAIL}: $*"
    sync
    poweroff -f || true
    exit 1
}


# --------------------------------------------------------------------------- #
# Gatilho: SOMENTE fw_cfg (QEMU).
# --------------------------------------------------------------------------- #
# O modo apaga um disco inteiro sem confirmação. Aceitar também
# `reims.autoinstall=1` na linha de comando do kernel deixava um usuário no
# GRUB (tecla `e`) transformar uma ISO de produção num wipe automático, com
# usuário/senha padrão. fw_cfg só existe em QEMU, então uma máquina real não
# tem como ativá-lo.
#
# `reims.verify*` continua vindo da linha de comando do kernel instalado — mas
# esse parâmetro só é escrito pelo próprio autoinstall, no sistema alvo, e o
# verificador é read-only.
fw_cfg_param() {
    local node="/sys/firmware/qemu_fw_cfg/by_name/opt/reims/$1/raw"
    [[ -r "${node}" ]] || return 0
    tr -d '\0' < "${node}"
}

if [[ "$(fw_cfg_param autoinstall)" != "1" ]]; then
    log "sem fw_cfg opt/reims/autoinstall=1 (não é a VM de CI); saindo sem instalar."
    exit 0
fi

DISK="$(fw_cfg_param disk)"; DISK="${DISK:-/dev/vda}"
USER_NAME="$(fw_cfg_param user)"; USER_NAME="${USER_NAME:-reims}"
USER_PASS="$(fw_cfg_param password)"
TARGET_HOSTNAME="$(fw_cfg_param hostname)"; TARGET_HOSTNAME="${TARGET_HOSTNAME:-reims-smoke}"

log "instalação não assistida: disco=${DISK} usuário=${USER_NAME} host=${TARGET_HOSTNAME}"

# --------------------------------------------------------------------------- #
# Guardas de segurança (o particionamento é `erase`, sem confirmação)
# --------------------------------------------------------------------------- #
[[ -b "${DISK}" ]] || die "disco alvo ${DISK} não existe (devices: $(lsblk -dnpo NAME | tr '\n' ' '))"

# 1. Senha obrigatória e nunca a padrão. Um disco de CI não tem valor, mas um
#    notebook apagado por engano sim; e uma conta com sudo e senha conhecida é
#    pior do que não instalar.
[[ -n "${USER_PASS}" ]] || die "fw_cfg opt/reims/password ausente (senha obrigatória)"
if [[ "${#USER_PASS}" -lt 8 ]]; then
    die "senha do modo não assistido tem menos de 8 caracteres"
fi
# Comparação por substring e sem diferenciar maiúsculas: um `case` contra o
# valor inteiro deixaria "PASSWORD" ou "reims-2024" passarem.
if printf '%s' "${USER_PASS}" \
        | grep -qiE 'reims|password|changeme|ubuntu|admin|1234|qwerty|letmein'; then
    die "senha padrão ou derivada do produto recusada: use uma senha própria"
fi

# 2. Allowlist de dispositivos. O Calamares não aceita "use este disco": o
#    seletor é preenchido com TODOS os discos e a opção `erase` apaga o que
#    estiver selecionado. A única forma de garantir o alvo é exigir que exista
#    exatamente um disco — e que seja o DISK informado.
#
#    `lsblk` classifica como TYPE "disk" todo bloco sem `device/type` no sysfs
#    (é o default do util-linux), então zram/ram/nbd também saem como "disk"
#    mesmo não sendo armazenamento. No live do Lubuntu o zram-config.service
#    roda no boot e cria /dev/zram0; sem excluir esses nomes o guard contava
#    "encontrado(s) 2: /dev/zram0 /dev/vda" e recusava instalar — foi a causa
#    exata da segunda build nightly. Eles são dispositivos de RAM/rede em
#    memória e nunca aparecem no seletor do Calamares; todo disco real
#    (sd*, vd*, nvme*, hd*, xvd*, mmcblk*) continua contando, então a garantia
#    de "um único disco" não afrouxa.
block_disks() {
    lsblk -dnpo NAME,TYPE 2>/dev/null \
        | awk '$2 == "disk" { print $1 }' \
        | grep -vE '/dev/(zram|ram|nbd)[0-9]+$' \
        || true
}
mapfile -t DISKS < <(block_disks)
[[ "${#DISKS[@]}" -eq 1 ]] \
    || die "esperado exatamente 1 disco, encontrado(s) ${#DISKS[@]}: ${DISKS[*]:-nenhum}. Recusando apagar um disco arbitrário."
[[ "${DISKS[0]}" == "${DISK}" ]] \
    || die "o único disco é ${DISKS[0]}, mas opt/reims/disk pediu ${DISK}"

# 3. Só apaga disco vazio. Protege contra rodar num computador com sistema
#    instalado (que também tem exatamente um disco).
# shellcheck disable=SC2013
if findmnt -rno SOURCE,TARGET | awk '{print $1}' | grep -q "^${DISK}"; then
    die "${DISK} tem partições montadas; recusando apagar"
fi
if lsblk -lnpo NAME,FSTYPE "${DISK}" 2>/dev/null | awk 'NR > 1 && $2 != "" { found=1 } END { exit !found }'; then
    die "${DISK} já contém sistemas de arquivos; recusando apagar"
fi

[[ -f /etc/calamares/auto/settings-auto.conf ]] \
    || die "/etc/calamares/auto/settings-auto.conf ausente no ISO"
[[ -f /etc/calamares/auto/partition-auto.conf ]] \
    || die "/etc/calamares/auto/partition-auto.conf ausente no ISO"

# `calamares -c DIR` lê settings/branding/modules de DIR (não de /etc/calamares):
# copia a árvore inteira e troca o settings.conf e o partition.conf pelos do
# modo não assistido.
cp -a /etc/calamares/. "${RUN_DIR}/calamares/"
cp -f "${RUN_DIR}/calamares/auto/settings-auto.conf" "${RUN_DIR}/calamares/settings.conf"
cp -f "${RUN_DIR}/calamares/auto/partition-auto.conf" "${RUN_DIR}/calamares/modules/partition.conf"
rm -rf "${RUN_DIR}/calamares/auto"

# `calamares -c DIR` substitui o app-data dir inteiro (Calamares::setAppDataDir),
# então settings, branding, modules E qml passam a ser procurados em DIR. O QML
# NÃO está em /etc/calamares (é conteúdo do pacote, /usr/share/calamares/qml):
# sem ele o Calamares 3.3.5 sai com EXIT_FAILURE em initQmlModulesDir()
# ("Cowardly refusing to continue startup without a QML directory.") — foi
# exatamente o `Calamares terminou com código 1` em ~1s da build de 2026-12-07.
QML_DIR=""
QML_CANDIDATES="${REIMS_QML_CANDIDATES:-/usr/share/calamares/qml /usr/lib/x86_64-linux-gnu/calamares/qml /usr/lib/calamares/qml}"
# `$QML_CANDIDATES` fica sem aspas de propósito: é uma lista separada por espaço.
# shellcheck disable=SC2086
for candidate in ${QML_CANDIDATES}; do
    if [[ -d "${candidate}" ]]; then
        QML_DIR="${candidate}"
        break
    fi
done
[[ -n "${QML_DIR}" ]] \
    || die "diretório QML do Calamares ausente (esperado /usr/share/calamares/qml): a ISO não consegue iniciar o instalador"
mkdir -p "${RUN_DIR}/calamares"
ln -sfn "${QML_DIR}" "${RUN_DIR}/calamares/qml"
# branding também é obrigatório (initBranding() sai com EXIT_FAILURE também) e o
# settings auto usa `branding: reims`: falhe aqui, com motivo, em vez de deixar
# o Calamares morrer com um "código 1" sem contexto.
[[ -f "${RUN_DIR}/calamares/branding/reims/branding.desc" ]] \
    || die "branding 'reims' ausente em /etc/calamares/branding/reims (settings auto aponta para ele)"
log "calamares: settings + branding + modules de /etc/calamares, QML de ${QML_DIR}"

# Headless: plugin VNC do Qt5 (já vem com o libqt5gui5), sem X nem WM. O
# harness conecta em :5901 e manda Enter. Não mexer em
# QT_QPA_PLATFORM_PLUGIN_PATH: o plugin está no caminho padrão do Qt e uma
# variável vazia pode ser interpretada como "procure no diretório atual".
export QT_QPA_PLATFORM="vnc:port=${VNC_PORT}"
export DEBIAN_FRONTEND=noninteractive
export LC_ALL=C.UTF-8
# O Calamares grava o session.log em QStandardPaths::CacheLocation. Como unit de
# sistema, nem HOME nem XDG_CACHE_HOME existem, e o arquivo ia para um caminho
# imprevisível: a coleta de falha dizia "nenhum session.log encontrado" e o
# motivo real se perdia. Fixar os dois deixa o log em /root/.cache/calamares/.
export HOME=/root
export XDG_CACHE_HOME=/root/.cache
mkdir -p "${XDG_CACHE_HOME}"

emit_tail() {
    local path="$1" label="$2" lines="${3:-60}"
    [[ -f "${path}" ]] || return 0
    log "---- últimas ${lines} linhas de ${label} ----"
    while IFS= read -r calamares_line; do
        emit "    ${calamares_line}"
    done < <(tail -n "${lines}" "${path}")
}

collect_calamares_log() {
    local src
    # stdout/stderr do processo primeiro: ele existe mesmo quando o Calamares
    # morre antes de abrir o session.log (argumento inválido, plugin Qt ausente).
    emit_tail "${RUN_DIR}/calamares-stdout.log" "${RUN_DIR}/calamares-stdout.log"
    for src in "${XDG_CACHE_HOME}/calamares/session.log" \
               /root/.cache/calamares/session.log \
               /home/*/.cache/calamares/session.log; do
        [[ -f "${src}" ]] || continue
        cp -f "${src}" "${RUN_DIR}/calamares-session.log" 2>/dev/null || true
        emit_tail "${src}" "${src}"
        return 0
    done
    log "nenhum session.log do Calamares encontrado"
}

log "iniciando Calamares (VNC :${VNC_PORT}, -c ${RUN_DIR}/calamares)"

# Nada de rede aqui. O harness NÃO fala mais com o VNC de fora: o próprio guest
# aperta "Next" por loopback (reims-vnc-advance). A tentativa anterior usava o
# hostfwd do slirp e dependia da rede de usuário do QEMU entregar o pacote no
# endereço do guest, o que num live CD com NetworkManager pode nunca acontecer —
# foi a rodada de 90 min sem sinal nenhum (47928349774).

# Prova, do lado do guest, que o servidor VNC existe e ONDE ele escuta. Sem isto
# a única evidência de falha era o timeout do harness no host, que não distingue
# "o Calamares não abriu o VNC" de "abriu em 127.0.0.1 e o hostfwd do slirp
# entrega em 10.0.2.15" (o caso que queimou 90 min na build 47928349774).
vnc_listener_line() {
    ss -ltn 2>/dev/null | awk -v p=":${VNC_PORT}" '$4 ~ p "$" { print; exit }'
}

report_vnc_state() {
    local line
    line="$(vnc_listener_line)"
    if [[ -n "${line}" ]]; then
        log "VNC :${VNC_PORT} escutando [${line}]; processos calamares: $(pgrep -c -x calamares 2>/dev/null || echo 0)"
    else
        log "VNC :${VNC_PORT} NÃO escutando; processos calamares: $(pgrep -c -x calamares 2>/dev/null || echo 0)"
    fi
}

set +e
calamares -d -c "${RUN_DIR}/calamares" >>"${RUN_DIR}/calamares-stdout.log" 2>&1 &
CALAMARES_PID=$!
set -e

# Depois que o Qt inicializa o plugin VNC a porta passa a escutar. Se isso não
# acontecer em ~3 min o harness nunca vai conseguir mandar o "Next" que o
# Calamares 3.3.5 exige, então a instalação é impossível: falhe AGORA, com a
# saída do processo, em vez de deixar o harness esperando o timeout de 90 min.
VNC_GRACE_S=180
vnc_ready=0
for _ in $(seq 1 $(( VNC_GRACE_S / 2 ))); do
    if [[ -n "$(vnc_listener_line)" ]]; then
        vnc_ready=1
        break
    fi
    if ! kill -0 "${CALAMARES_PID}" 2>/dev/null; then
        break
    fi
    sleep 2
done
report_vnc_state

if [[ "${vnc_ready}" -eq 0 ]]; then
    # A saída do próprio Calamares (avisos do Qt, "Failed to initialize screen",
    # plugin ausente) é a explicação; sem ela o motivo fica no guest.
    collect_calamares_log
    # Encerra o processo antes do poweroff para não deixar filho órfão.
    kill "${CALAMARES_PID}" 2>/dev/null || true
    wait "${CALAMARES_PID}" 2>/dev/null || true
    die "Calamares não abriu o VNC :${VNC_PORT} em ${VNC_GRACE_S}s (sem ele o harness não consegue avançar a instalação)"
fi

# Quem aperta "Next" é o PRÓPRIO guest, por loopback. Antes isso vinha do host
# via hostfwd do slirp, o que dependia da rede de usuário do QEMU entregar o
# pacote no address do guest — e num live CD com NetworkManager isso pode nunca
# acontecer (build 47928349774: 90 min de "VNC indisponível"). Loopback não
# precisa de NIC nem de DHCP, então o único requisito que resta é o plugin VNC
# do Qt, já verificado acima.
ADVANCE=(python3 /usr/local/sbin/reims-vnc-advance --port "${VNC_PORT}")
if [[ ! -x /usr/local/sbin/reims-vnc-advance && ! -f /usr/local/sbin/reims-vnc-advance ]]; then
    log "aviso: reims-vnc-advance ausente; o Calamares não vai receber Enter"
    ADVANCE=()
fi

if [[ "${#ADVANCE[@]}" -gt 0 ]]; then
    log "avançando o Calamares por loopback (${ADVANCE[*]})"
    set +e
    "${ADVANCE[@]}" >>"${RUN_DIR}/calamares-advance.log" 2>&1 &
    ADVANCE_PID=$!
    set -e
fi

# Espelha o log do Calamares para o serial enquanto ele roda. Antes o log só era
# lido quando o processo TERMINAVA, então uma instalação que nunca termina (o
# caso que queimou 90 min duas vezes) não mostrava uma linha sequer — o serial
# parava em "iniciando Calamares". A cada 30s as linhas novas vão para o serial.
mirror_calamares_log() {
    local src="${XDG_CACHE_HOME}/calamares/session.log" offset=0 chunk line
    while sleep 30; do
        [[ -f "${src}" ]] || continue
        # `tail -c +N` lê a partir do offset: nada é repetido nem perdido.
        chunk="$(tail -c +$(( offset + 1 )) "${src}" 2>/dev/null)"
        [[ -n "${chunk}" ]] || continue
        offset=$(( offset + ${#chunk} ))
        while IFS= read -r line; do
            [[ -n "${line}" ]] || continue
            emit "  [calamares] ${line}"
        done <<< "${chunk}"
    done
}

mirror_calamares_log &
MIRROR_PID=$!

set +e
wait "${CALAMARES_PID}"
CALAMARES_RC=$?
set -e
# O avançador e o espelho só servem enquanto o instalador existe; encerra os dois
# para não deixar processo pendurado atrás do poweroff.
for extra_pid in "${ADVANCE_PID:-}" "${MIRROR_PID:-}"; do
    [[ -n "${extra_pid}" ]] || continue
    kill "${extra_pid}" 2>/dev/null || true
    wait "${extra_pid}" 2>/dev/null || true
done
log "Calamares terminou com código ${CALAMARES_RC}"
emit_tail "${RUN_DIR}/calamares-advance.log" "${RUN_DIR}/calamares-advance.log" 20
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
    grep -q "reims.verify=1" "${GRUB_DEFAULT_FILE}" || need_console=1
    if [[ "${need_console}" -eq 1 ]]; then
        # systemd.show_status=1 imprimia a lista de serviços na tela do
        # usuário a cada boot e a cada desligamento ("um monte de letra") e
        # ainda impedia a splash do Plymouth de aparecer. O console serial
        # continua, que é o que o verificador do primeiro boot usa.
        # Sem `console=ttyS0`: um console serial na cmdline faz o Plymouth não
        # assumir a tela (splash some, aparece o texto do systemd). O
        # verificador escreve direto em /dev/ttyS0, então o harness continua
        # lendo o resultado pelo serial.
        extra=" systemd.show_status=0"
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
emit "${MARKER_OK}"
sync
poweroff -f || true
