# ISO download site (reims-desktop.stageapps.com.br)

Publishes the **Reims Desktop ISOs** at
<https://reims-desktop.stageapps.com.br>, with a download page, `.sha256`
sidecars and a `manifest.json` (consumed by the Reims USB Flasher).

The only ISO produced today is the **Lubuntu remaster** (~2.7 GiB), which does
not fit the 2 GiB per-asset limit of GitHub Releases: its workflow uploads the
file directly to the VPS. `sync-isos.sh` keeps mirroring any ISO attached to a
GitHub Release.

## How it works

```
deploy-isos.yml (after every ISO build, or manually)
   ├── SSH into the VPS (VPS_* secrets)
   ├── copies docker-compose.yml + nginx.conf + sync/render scripts
   ├── docker compose up -d  (nginx on 127.0.0.1:3510)
   ├── sync-isos.sh downloads the N newest ISOs straight from GitHub on the VPS
   ├── render-iso-site.sh generates manifest.json + index.html
   ├── registers reims-desktop.stageapps.com.br with the nameserver (Traefik)
   └── health check https://…/manifest.json

build-iso-lubuntu.yml (v* tag or dispatch)
   ├── build + slim (MAX_ISO_BYTES=0: goes past 2 GiB)
   ├── rsync the ISO to ~/apps/reims-iso/isos/.incoming/
   └── publish-local-iso.sh: renames it with the version, computes sha256,
       writes .meta, removes the previous local version of the same flavor and
       re-renders the site
```

Each ISO has a `<file>.iso.meta` (key=value) with `version`, `flavor`
(e.g. `lubuntu`; inferred from the file name when omitted), `name` (human
label), `published_at` and `source` (`github`/`local`). `render-iso-site.sh`
reads that metadata, ensures the `.sha256` sidecar and atomically writes
`manifest.json` + `index.html`.

`sync-isos.sh` only deletes the ISOs it downloaded itself (tracked in
`.github-managed`); files published through other paths are preserved.

## Required secrets (Settings → Secrets and variables → Actions)

| Secret | Purpose |
|---|---|
| `VPS_HOST` | VPS SSH host |
| `VPS_USER` | SSH user (must be in the `docker` group) |
| `TS_OAUTH_CLIENT_ID` | Tailscale OAuth client do CI (`tag:ci`) |
| `TS_OAUTH_CLIENT_SECRET` | secret do mesmo OAuth client |
| `VPS_PUBLIC_IP` | IP used as the Traefik target |
| `TRAEFIK_API_KEY` | nameserver API key |
| `TRAEFIK_PROJECT_ID` | nameserver project |

The Lubuntu build uses the first four (rsync upload) and does not need the
`TRAEFIK_*` secrets.

## Running manually

```bash
# sync the ISOs from GitHub
gh workflow run deploy-isos.yml -R joaosantiag0/reims-desktop --ref development

# publish the Lubuntu remaster (optional label, defaults to dev-<commit>)
gh workflow run build-iso-lubuntu.yml -R joaosantiag0/reims-desktop \
  --ref development -f version=dev-test
```

`workflow_dispatch` only works once the workflow file is on the default branch
(`main`); `workflow_run` also checks out the default branch. Until the
`development → main` merge happens, automatic deploys do not run.

## Download page

`GET https://reims-desktop.stageapps.com.br/` returns the `index.html` generated
by `render-iso-site.sh`: a static page with the latest ISOs, size, version,
checksum and links to GitHub Releases — the simplest path for anyone who just
wants to download an ISO without using the flasher.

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

The flasher uses this manifest as a complement to GitHub Releases and
deduplicates by `(version, flavor)` — that is how the Lubuntu image shows up in
the list even though it is larger than 2 GiB.
