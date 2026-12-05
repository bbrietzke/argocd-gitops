# Chatto: team chat at chat.brietzke.me

[Chatto](https://github.com/chattocorp/chatto) **0.6.1** (AGPL-3.0) at **https://chat.brietzke.me**
(public, through the Cloudflare tunnel) and **https://chat.faultycloud.xyz** (LAN). Logins go through
**Pocket ID** only (kube-olympians `brietzke-auth`). Its data lives in a **separate NATS server**
with JetStream, not Chatto's embedded one.

Deployed by Argo CD (`apps/brietzke-chat.yaml`, automated sync, prune and self-heal) from three sources:
- the `nats` chart (**2.15.3**, pinned) with `helm/nats-values.yaml`
- this repo as `$values`
- `overlays/olympians`: namespace, ExternalSecrets (sync wave -1), Chatto, both routes

| Task | How |
| --- | --- |
| Change config | Edit `base/config.yaml` and commit. Argo CD applies it but **doesn't restart Chatto**, which reads its environment only at start: then `kubectl -n chatto rollout restart deployment/chatto` |
| Change a secret | Change it in Bitwarden, `kubectl -n chatto annotate externalsecret chatto-secrets force-sync=$(date +%s) --overwrite`, then restart as above. Read "Secrets" first: some can't change without consequences |
| Take it off the internet / back | Remove / restore `route-public.yaml` in `overlays/olympians/kustomization.yaml` and commit. Chatto keeps running, and the LAN name still answers (but see "Login") |
| Operator CLI (recovery, accounts, roles) | `kubectl -n chatto exec deploy/chatto -- /chatto operator user list`. Root-equivalent; the socket is only inside the pod |
| Look at NATS | `kubectl -n chatto exec deploy/chatto -- nats stream ls` (the image's `nats` CLI uses Chatto's connection settings) |
| Upgrade Chatto | Change the image digest in `base/chatto.yaml` (`docker buildx imagetools inspect ghcr.io/chattocorp/chatto:<version>`; tags have no `v`) and commit. Read the release notes |
| Upgrade NATS | Change `targetRevision` in `apps/brietzke-chat.yaml` and commit |
| Remove | Top-level README, "Removing a component". **The NATS volume holds every message, account and upload** |

## Login: Pocket ID
- **Pocket ID client "Chatto":** confidential. Callback
  `https://chat.brietzke.me/auth/providers/pocket-id/callback`, launch URL `https://chat.brietzke.me`.
  The client ID and secret are in Bitwarden (`chatto/chatto-oidc/CLIENT_ID`, `…/CLIENT_SECRET`).
- **Who may sign in** is set in Pocket ID: the client's **Allowed User Groups**. Pocket ID denies
  everyone until groups are selected or the client is unrestricted.
- **The first sign-in creates the account** (`AUTO_PROVISION=true`): the user confirms a username,
  suggested from `preferred_username`. Accounts are matched by Pocket ID's issuer and subject, never
  by email.
- **No passwords:** password login and email signup are off (`CHATTO_AUTH_DIRECT_*=false`). So
  there's no email setup, and no password reset either.
- **Owner:** `CHATTO_OWNERS_EMAILS` (Bitwarden `chatto/chatto-owners/OWNERS_EMAILS`, comma-separated)
  gives the owner role to an account whose **verified** email matches. Chatto stores Pocket ID's
  email only when Pocket ID sends `email_verified: true`. If the role doesn't appear after the first
  sign-in, assign it with the operator CLI: `/chatto operator user list`, then
  `/chatto operator user role add <USER_ID> <role>`.
- **The provider ID `pocket-id` is part of every account link and the callback URL. Don't change it.**
- **The LAN name** (`chat.faultycloud.xyz`) is an alias origin (`CHATTO_WEBSERVER_ALLOWED_ORIGINS`).
  Sign-in still goes through Pocket ID and back to the public `chat.brietzke.me`, so it needs the
  internet even on the LAN.

## Secrets (Bitwarden, via `base/external-secrets.yaml`)
| Bitwarden secret | Use |
| --- | --- |
| `chatto/chatto-nats/token` | NATS client token: the NATS server (`NATS_TOKEN`) and Chatto (`CHATTO_NATS_CLIENT_TOKEN`) both read it. Change it, then restart NATS and Chatto together |
| `chatto/chatto-secrets/CORE_SECRET_KEY` | Sessions, tokens, OAuth codes and invitation codes. **Changing it logs everyone out** and voids pending invitations |
| `chatto/chatto-secrets/COOKIE_SIGNING_SECRET`, `…/COOKIE_ENCRYPTION_SECRET` | Browser-flow cookies and CSRF proofs |
| `chatto/chatto-secrets/ASSETS_SIGNING_SECRET` | Signed upload URLs. Changing it breaks links already handed out |
| `chatto/chatto-oidc/CLIENT_ID`, `…/CLIENT_SECRET` | The Pocket ID client |
| `chatto/chatto-owners/OWNERS_EMAILS` | Owner email(s), kept out of git |

The NATS token and the four Chatto secrets are random 32-byte hex values (`openssl rand -hex 32`).

## Design

| Part | Choice |
| --- | --- |
| Chatto | `ghcr.io/chattocorp/chatto:0.6.1`, pinned by digest (amd64 and arm64). Configured by environment variables only (`base/config.yaml` + Secret `chatto-secrets`); with no `chatto.toml`, Chatto reads the environment alone. Runs `/chatto run` directly as UID 1000: the image's entrypoint starts as root just to remap the user, which `restricted` doesn't allow. Read-only root filesystem with emptyDirs for `/tmp`, home and the search index |
| Replicas | **1.** Chatto keeps no local state, but each replica holds the whole server's read models in memory, so more replicas add availability, not capacity. All replicas must share the secrets in "Secrets". Startup replays the history from NATS; the startup probe allows 10 minutes, as upstream does |
| NATS | The official `nats` chart: **one node** with JetStream on a 10Gi `ceph-rbd-ssd` volume plus a 256Mi memory store (Chatto's `MEMORY_CACHE` bucket needs one; with none, Chatto won't start), token auth, no nats-box, no PodDisruptionBudget. All pods run as UID 1000 under `restricted`. A NetworkPolicy lets only Chatto reach :4222 (and Prometheus the exporter on :7777). `CHATTO_NATS_REPLICAS=1` matches the one node |
| Storage | Everything, uploads included, is in NATS (`CHATTO_CORE_ASSETS_STORAGE_BACKEND` defaults to `nats`). **Not backed up yet** (see "Not done yet") |
| Search | Enabled, with the bundled Bleve index on an emptyDir (2Gi limit). It's disposable: after a restart Chatto rebuilds it from the message history |
| Media | Image processing in-process (`CHATTO_ASSET_PROCESSING_ENABLED`; ffmpeg is in the image). Video uploads are off |
| Exposure | Public: HTTPRoute `chatto-public` on `traefik-public` (tunnel wildcard covers `chat.brietzke.me`). LAN: `chatto-lan` on `traefik-gateway`. Chatto trusts `X-Forwarded-*` only from the pod CIDR (Traefik), as Pocket ID does |
| Metrics | Chatto's per-process metrics (:9090) and deployment-wide exporter (:9100), NATS through the chart's exporter sidecar: PodMonitors for both |
| Namespace | `chatto`: `cost-center: brietzke`, `olympians/exposure: public`, `olympians/traefik-gateway: allowed`, Pod Security `restricted` |

## Not done yet
- **Backups.** The NATS volume is the only copy of all messages, accounts and uploads. Chatto has its
  own backup command (`chatto backup`, encrypted, optionally with keys); see
  https://docs.chatto.run/guides/operations/backup-restore/. Or snapshot the PVC.
- **Voice and video calls** need a LiveKit server (`CHATTO_LIVEKIT_*`).
- **Web Push notifications** need VAPID keys (`CHATTO_PUSH_*`).
- **High availability:** a 3-node NATS cluster (`config.cluster` in the chart) with
  `CHATTO_NATS_REPLICAS=3`, then more Chatto replicas. Existing streams keep their replica count until
  changed, so this is a migration, not a setting.
- **Grafana dashboard** for Chatto's metrics.
