# Site de downloads das ISOs (reims-desktop.stageapps.com.br)

Publica as **ISOs mais recentes** do GitHub Releases em
<https://reims-desktop.stageapps.com.br>, com página de download, `.sha256` e
`manifest.json` (consumível pelo Reims USB Flasher).

Também serve o **remaster do Lubuntu** (~2,7 GiB), que não cabe no limite de
2 GiB por asset do GitHub Releases: o workflow dele envia o arquivo direto para
a VPS.

## Como funciona

```
deploy-isos.yml (após cada build de ISO ou manual)
   ├── SSH na VPS (secrets VPS_*)
   ├── copia docker-compose.yml + nginx.conf + sync/render scripts
   ├── docker compose up -d  (nginx em 127.0.0.1:3510)
   ├── sync-isos.sh baixa as N ISOs mais novas direto do GitHub na VPS
   ├── render-iso-site.sh gera manifest.json + index.html
   ├── registra reims-desktop.stageapps.com.br no nameserver (Traefik)
   └── health check https://…/manifest.json

build-iso-lubuntu.yml (tag v* ou dispatch)
   ├── build + slim (MAX_ISO_BYTES=0: passa dos 2 GiB)
   ├── rsync do ISO para ~/apps/reims-iso/isos/.incoming/
   └── publish-local-iso.sh: renomeia com a versão, calcula sha256, grava
       .meta, remove a versão local anterior do mesmo flavor e re-renderiza
```

Cada ISO tem um `<arquivo>.iso.meta` (chave=valor) com `version`, `flavor`
(`minimal`/`lubuntu`), `name` (rótulo humano), `published_at` e `source`
(`github`/`local`). O `render-iso-site.sh` lê esses metadados, garante o
`.sha256`, e gera `manifest.json` + `index.html` de forma atômica.

O `sync-isos.sh` só apaga as ISOs que ele mesmo baixou (lista em
`.github-managed`); arquivos publicados por outros caminhos são preservados.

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

O build do Lubuntu usa os quatro primeiros (envio por rsync) e não precisa dos
`TRAEFIK_*`.

## Rodar manualmente

```bash
# sincronizar as ISOs do GitHub
gh workflow run deploy-isos.yml -R joaosantiag0/reims-desktop --ref development

# publicar o remaster do Lubuntu (rótulo opcional, padrão dev-<commit>)
gh workflow run build-iso-lubuntu.yml -R joaosantiag0/reims-desktop \
  --ref development -f version=dev-teste
```

Os `workflow_dispatch` só funcionam com o arquivo na branch padrão (`main`);
`workflow_run` também faz checkout da default branch. Enquanto o merge
`development → main` não acontece, os deploys automáticos não rodam.

## Página de download

`GET https://reims-desktop.stageapps.com.br/` devolve o `index.html` gerado pelo
`render-iso-site.sh`: uma página estática com as ISOs mais recentes, tamanho,
versão, checksum e links para as Releases do GitHub — o caminho mais simples
para quem só quer baixar a ISO sem usar o flasher.

## Manifest

`GET https://reims-desktop.stageapps.com.br/manifest.json`

```json
{
  "generated_at": "2026-12-04T00:00:00Z",
  "isos": [
    {"name": "reims-os-lubuntu-24.04-amd64-0.3.0.iso", "label": "Reims Desktop 0.3.0 (Lubuntu)",
     "version": "0.3.0", "flavor": "lubuntu",
     "url": "/reims-os-lubuntu-24.04-amd64-0.3.0.iso", "size": 2704592896,
     "sha256": "…", "published_at": "2026-12-03T22:32:00Z"}
  ]
}
```

O flasher usa esse manifest como complemento às Releases do GitHub e deduplica
por `(version, flavor)` — é assim que o Lubuntu aparece na lista mesmo tendo
mais de 2 GiB.
