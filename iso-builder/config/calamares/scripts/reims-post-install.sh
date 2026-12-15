#!/bin/bash
# ==============================================================================
# Reims Desktop - hooks de pós-instalação do Calamares
#
# Executado DENTRO do sistema instalado pelo módulo shellprocess
# (iso-builder/config/calamares/modules/shellprocess_post_install.conf).
#
# O Calamares (CommandList) rejeita comandos com variáveis de shell não
# declaradas (`$g`, `$3`, `$1`, `$u`, ...): "The commands use variables that
# are not defined". Por isso a lógica com `for`/`awk`/`$` vive aqui, num script,
# e o módulo só chama o caminho absoluto.
# ==============================================================================
set -euo pipefail

log() { echo "[reims-post-install] $*"; }

# No `systemctl enable` may take the hook down: under `set -e`, a unit missing
# from the installed system (bluetooth on some bases, sddm absent, ...) aborted
# the whole script, and SSH — enabled AFTER it — was never enabled. That was
# the "ssh is not active" report on the installed system.
enable_unit() {
    local unit="$1"
    if ! systemctl enable "$unit" >/dev/null 2>&1; then
        log "aviso: não foi possível habilitar ${unit}"
    fi
}

# --- SSH first: it is how the user gets into the machine ---------------------
# openssh-server ships in the image; if a build ever comes without it, install
# it here (offline when the package is cached) without failing the install.
if ! command -v sshd >/dev/null 2>&1 && ! dpkg -s openssh-server >/dev/null 2>&1; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y openssh-server >/dev/null 2>&1 || \
        log "aviso: openssh-server não pôde ser instalado; o SSH ficará indisponível"
fi
ssh-keygen -A 2>/dev/null || true
# Ubuntu 24.04 ships socket activation: `ssh.service` stays "inactive (dead)"
# while ssh.socket owns port 22. Disable the socket and enable the daemon so
# `systemctl status ssh` shows the service active after boot.
systemctl disable ssh.socket >/dev/null 2>&1 || true
enable_unit ssh.service
ufw allow 22/tcp comment 'Reims Desktop SSH' >/dev/null 2>&1 || true

# Garante os grupos e adiciona todos os usuários humanos (UID >= 1000) um
# grupo por vez: `usermod -aG a,b,c` aborta por inteiro se algum grupo faltar.
for g in kvm render video; do
    getent group "$g" >/dev/null 2>&1 || groupadd -r "$g" || true
done

while IFS= read -r u; do
    for g in kvm render video; do
        usermod -aG "$g" "$u" || true
    done
done < <(awk -F: '$3 >= 1000 && $3 < 65534 { print $1 }' /etc/passwd)

enable_unit sddm
enable_unit NetworkManager
enable_unit bluetooth

# Remove bloatware e programas residuais do Lubuntu
apt-get purge -y libreoffice-core libreoffice-common vlc vlc-bin vlc-data firefox thunderbird transmission-qt transmission-common 2048-qt gnome-mines aisleriot skanlite kcalc noblenote featherpad* qtpass* redshift* texinfo* info vim* picom* compton* imagemagick* lximage-qt* screengrab* 2>/dev/null || true
apt-get autoremove --purge -y || true
snap remove --purge firefox thunderbird 2>/dev/null || true

rm -f /home/*/Desktop/*calamares*.desktop /home/*/Desktop/install-reims.desktop \
      /home/*/Área\ de\ Trabalho/*calamares*.desktop \
      /home/*/Área\ de\ Trabalho/install-reims.desktop \
      /etc/skel/Desktop/*calamares*.desktop \
      /etc/skel/Área\ de\ Trabalho/*calamares*.desktop \
      /usr/share/applications/*calamares*.desktop 2>/dev/null || true

# Inicialização automática do Reims Desktop Control
mkdir -p /etc/xdg/autostart
cp -f /usr/share/applications/reims-desktop.desktop /etc/xdg/autostart/reims-desktop.desktop 2>/dev/null || true

# Tema oficial do GRUB do Reims Desktop no disco instalado
/usr/bin/reims-boot-theme-apply || true
