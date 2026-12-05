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

systemctl enable sddm
systemctl enable NetworkManager
systemctl enable bluetooth
ssh-keygen -A 2>/dev/null || true
systemctl enable ssh.socket 2>/dev/null || true
systemctl enable ssh 2>/dev/null || true
ufw allow 22/tcp comment 'Reims Desktop SSH' 2>/dev/null || true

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
