# Reims Web

Console web (estilo Proxmox VE) para gerenciar as VMs macOS aceleradas do Reims
Desktop a partir de qualquer navegador, sem abrir mão do `reims-ctl` como
backend. Escuta em **`:8006`** (mesma porta convencionada pelo Proxmox).

- **Backend:** FastAPI + WebSocket (uvicorn), reutilizando **1:1** a camada core
  Qt-free do `reims-gui` (`reims_gui.core.ctl_client`, `system_stats`,
  `models`, `i18n`, `web_security`).
- **Frontend:** SPA em **React + TypeScript + Tailwind**, compilada com **Vite**
  para `src/reims_web/static` e **versionada no repositório** — o ISO/.deb nunca
  precisa de Node no momento da instalação. Um fingerprint
  (`scripts/frontend_bundle.py`) garante que o bundle commitado corresponde às
  fontes.
- **Auth:** senha de administrador (PBKDF2-SHA256) → bearer token em memória
  (TTL 24 h), com **2FA TOTP opcional**. Configuração persistente em
  `web-auth.json`, compartilhada com o Control Center. Sem senha configurada,
  roda em modo aberto (apenas para dev/local).
- **Mock mode:** `--mock` conversa com o ctl em memória; desenvolva e teste em
  qualquer máquina (inclusive macOS, sem KVM/Vulkan), conforme `agents.md`.

## Funcionalidades

- **Dashboard:** cards de VM com status ao vivo, gráficos de CPU/RAM do host,
  diagnóstico (doctor), inventário de GPUs e estado do desktop/Modo VM.
- **Ciclo de vida:** criar (wizard com progresso em background), iniciar,
  desligar, force-stop e excluir.
- **Console no navegador:** captura a janela X11 do QEMU como **MJPEG**
  (`/api/vms/{name}/screen.mjpeg`) e encaminha mouse/teclado via `xdotool` —
  necessário porque o `reims-vgpu` não expõe VNC.
- **Snapshots e backups:** snapshots QCOW2 internos e via QMP (`savevm/loadvm/
  delvm`, com a VM ligada ou parada) e backups externos completos com restore.
- **Dispositivos:** anexar/remover instalador, dispositivos USB e discos extras,
  redimensionar disco, atualizar OpenCore e ler logs por VM.
- **Modo VM:** suspende/restaura o desktop LXQt pelo navegador.
- **i18n:** dicionários compartilhados com o `reims-gui` (pt_BR, en_US, es_ES).

## Rodar em desenvolvimento

```bash
cd reims-web
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Mock (sem KVM/Vulkan) — http://localhost:8006
PYTHONPATH=../reims-gui/src:src python -m reims_web --mock --dev

# Com auth (produção-like)
REIMS_WEB_PASSWORD=s3cret PYTHONPATH=../reims-gui/src:src python -m reims_web
```

Rebuildar o frontend após alterar a UI:

```bash
cd frontend
npm ci
npm run build          # gera ../src/reims_web/static
cd ..
python3 ../scripts/frontend_bundle.py write
```

## API

Todas as rotas (exceto login/status/i18n) exigem `Authorization: Bearer <token>`.

| Grupo | Rotas |
| :--- | :--- |
| Auth | `POST /api/login`, `POST /api/logout`, `GET /api/auth/status` |
| Web security | `GET /api/web-security`, `POST /api/web-security/auth`, `POST /api/web-security/2fa/{setup,confirm,disable}`, `POST /api/web-security/service/disable` |
| i18n | `GET /api/i18n?lang=` |
| VMs | `GET/POST /api/vms`, `POST /api/vms/{name}/{start,stop}`, `DELETE /api/vms/{name}` |
| Tarefas | `GET /api/tasks/{id}` |
| Console | `GET /api/vms/{name}/console`, `GET /api/vms/{name}/screen.mjpeg`, `POST /api/vms/{name}/input` |
| Snapshots | `GET /api/snapshots`, `POST /api/vms/{name}/snapshots`, `POST .../snapshots/{id}/restore`, `DELETE .../snapshots/{id}` |
| Backups | `GET /api/backups`, `POST /api/vms/{name}/backups`, `POST .../backups/{id}/restore`, `DELETE .../backups/{id}` |
| Dispositivos | `GET/POST /api/vms/{name}/usb`, `GET/POST /api/vms/{name}/disks`, `POST /api/vms/{name}/disk/resize`, `POST/DELETE /api/vms/{name}/installer`, `POST /api/vms/{name}/update-opencore` |
| Host | `GET /api/doctor`, `GET /api/gpus`, `GET /api/host`, `GET /api/stats`, `WS /api/ws/stats` |
| Desktop / Modo VM | `GET /api/desktop`, `POST /api/desktop/restore` |
| Logs e settings | `GET /api/vms/{name}/logs`, `GET /api/vms/{name}/settings`, `POST /api/vms/{name}/report` |
| Downloads | `GET /api/downloads`, `DELETE /api/downloads/{item}` |

## Produção (ReimsOS)

Empacotado como `reims-web`, com o serviço systemd `reims-web.service`
escutando em `0.0.0.0:8006`. Defina a senha do admin via
`/etc/reims/web-password` (`REIMS_WEB_PASSWORD_FILE`) ou `REIMS_WEB_PASSWORD`
no unit. A configuração de senha/2FA também pode ser feita pelo Control Center
(**Web Security**), que grava no mesmo `web-auth.json`.

## Testes

```bash
PYTHONPATH=../reims-gui/src:src python -m unittest discover -s tests -p "test_*.py"
python3 ../scripts/frontend_bundle.py check
```

## Roadmap (paridade Proxmox)

- [x] Dashboard com doctor, gráficos CPU/RAM ao vivo e cards de VM
- [x] Start/stop/force-stop/delete + wizard de criação com progresso
- [x] Auth por senha + token, 2FA TOTP e i18n (pt_BR/en_US/es_ES)
- [x] Console web (MJPEG + encaminhamento de input) e Modo VM
- [x] Snapshots, backups e gestão de USB/discos/instalador
- [x] Empacotamento `.deb` (`reims-web`) + unit systemd no ISO
- [ ] Métricas por VM via guest agent
