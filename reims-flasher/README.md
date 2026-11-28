# Reims USB Flasher (`reims-flasher`)

Utilitário desktop multiplataforma (**Windows, macOS e Linux**) em **Python + PySide6** para baixar a ISO do Reims OS (ou selecionar uma `.iso` / `.img` local), listar com segurança apenas pendrives USB removíveis e gerar um pendrive bootável com verificação SHA-256.

> **Aviso Legal:** O Reims Desktop e o Reims USB Flasher são projetos comunitários independentes e não oficiais, **sem qualquer vínculo ou afiliação com a Apple Inc. ou com o projeto upstream Reims (`steelbrain/reims-vgpu`)**. Nenhum binário proprietário da Apple é distribuído por este repositório.

---

## Como executar localmente

```bash
cd reims-flasher
uv run --with PySide6 python -m reims_flasher.main
```

Para testar a interface sem gravar em um pendrive real (modo mock):

```bash
REIMS_FLASHER_MOCK=1 PYTHONPATH=src uv run --with PySide6 python -m reims_flasher.main
```

---

## Como funciona em cada sistema

| Plataforma | Detecção de Pendrive | Desmontagem / Gravação | Elevação de Privilégios |
| --- | --- | --- | --- |
| **macOS** | `diskutil list -plist external physical` | `diskutil unmountDisk` + `/dev/rdiskN` | `osascript` (`administrator privileges`) |
| **Linux** | `lsblk -J -b` (`RM=1` ou `TRAN=usb`, filtrando discos de sistema) | `umount` + `/dev/sdX` + `fsync` | `pkexec` (Polkit) |
| **Windows** | PowerShell `Get-Disk` (`BusType=USB`, `IsSystem=False`) | `diskpart` + `\\.\PhysicalDriveN` | UAC (`ShellExecuteW(..., "runas")`) |

---

## Empacotamento (Windows, macOS, Linux)

Com `pyinstaller` instalado no ambiente do sistema alvo:

```bash
cd reims-flasher
pyinstaller --noconfirm --windowed --name "Reims USB Flasher" \
  --add-data "src/reims_flasher/i18n/locales:reims_flasher/i18n/locales" \
  src/reims_flasher/main.py
```

*(No Windows, substitua `:` por `;` em `--add-data`.)*

---

## Testes Automatizados

```bash
PYTHONPATH=reims-flasher/src pytest -v reims-flasher/tests
```

Com PySide6 real em modo headless:

```bash
QT_QPA_PLATFORM=offscreen PYTHONPATH=reims-flasher/src uv run --python reims-gui/.venv/bin/python --with pytest pytest -v reims-flasher/tests
```
