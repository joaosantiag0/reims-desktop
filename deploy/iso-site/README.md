# Site de downloads das ISOs (reims-desktop.stageapps.com.br)

Publica as **5 ISOs mais recentes** do GitHub Releases em
<https://reims-desktop.stageapps.com.br>, com página de download, `.sha256` e
`manifest.json` (consumível pelo Reims USB Flasher).

## Como funciona

```
workflow deploy-isos.yml
   ├── SSH na VPS (secrets VPS_*)
   ├── copia docker-compose.yml + nginx.conf + sync-isos.sh para ~/apps/reims-iso/
   ├── docker compose up -d  (nginx em 127.0.0.1:3510)
   ├── sync-isos.sh baixa as N ISOs mais novas direto do GitHub na VPS
   ├── registra reims-desktop.stageapps.com.br no nameserver (Traefik)
   └── health check https://…/manifest.json
```

O nginx serve a pasta `~/apps/reims-iso/isos/` com `index.html` gerado, suporte a
Range (retomada de download) e cache de 1 h para os `.iso`.

## Secrets necessários (Settings → Secrets and variables → Actions)

| Secret | Uso |
|---|---|
| `VPS_HOST` | host SSH da VPS |
| `VPS_USER` | usuário SSH (precisa estar no grupo `docker`) |
| `VPS_SSH_KEY` | chave privada |
| `VPS_KNOWN_HOSTS` | known_hosts (`ssh-keyscan`) |
| `VPS_PUBLIC_IP` | IP usado no alvo do Traefik |
| `TRAEFIK_API_KEY` | API do nameserver |
| `TRAEFIK_PROJECT_ID` | projeto no nameserver |

Opcional: variável `ISO_SITE_PORT` (padrão `3510`) e `ISO_SITE_DOMAIN`
(padrão `reims-desktop.stageapps.com.br`) — hoje estão no `env` do workflow.

## Rodar manualmente

```bash
gh workflow run deploy-isos.yml -R joaosantiag0/reims-desktop --ref development
gh run watch -R joaosantiag0/reims-desktop
```

Também roda sozinho ao fim de cada build de ISO (`workflow_run`). Para essa
automação valer, o workflow precisa estar na branch padrão (`main`) — ele entra
junto no merge `development → main`.

## Manifest

`GET https://reims-desktop.stageapps.com.br/manifest.json`

```json
{
  "generated_at": "2026-12-04T00:00:00Z",
  "isos": [
    {"name": "reims-os-lubuntu-24.04-amd64.iso", "version": "iso-lubuntu-24.04",
     "url": "/reims-os-lubuntu-24.04-amd64.iso", "size": 2704592896,
     "sha256": "…", "published_at": "2026-12-03T22:32:00Z"}
  ]
}
```

É isso que permite o flasher baixar a ISO do Lubuntu (2,7 GiB) sem depender do
limite de 2 GiB por asset do GitHub Releases.
