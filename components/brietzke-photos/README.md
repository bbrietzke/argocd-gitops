# Pixelfed: photo sharing at photos.brietzke.me

[Pixelfed](https://github.com/pixelfed/pixelfed) v0.15.2 (AGPL-3.0) at **https://photos.brietzke.me**. Logins go through **Pocket ID** (kube-olympians `brietzke-auth`). Deployed by Argo CD (`apps/brietzke-photos.yaml`, automated sync, prune and self-heal) from `overlays/olympians`; moved here on 2026-12-02 from the kube-olympians `pixelfed` branch, where it was an experiment. **Federation is off.**

| Task | How (`make` targets from `components/brietzke-photos/`) |
| --- | --- |
| Change config | Edit `base/config.yaml` and commit. Argo CD applies it but **doesn't restart Pixelfed**, which reads its environment only at start: then `kubectl -n pixelfed rollout restart deployment/pixelfed` |
| Change a secret | Change it in Bitwarden, `kubectl -n pixelfed annotate externalsecret pixelfed-secrets force-sync=$(date +%s) --overwrite`, then restart as above |
| Take it offline / back online | Remove / restore `route.yaml` in `overlays/olympians/kustomization.yaml` and commit. Pixelfed keeps running |
| Make someone admin (toggles) | `make admin ACCOUNT=<username>`, after their first login |
| Passport (OAuth for mobile apps) keys | `make passport-keys`, once per media volume (it skips if they exist) |
| Create the instance's ActivityPub actor | `make instance-actor`, once, after turning federation on |
| Remove | See "Uninstalling". **The media volume goes with it**; the database stays |

## Design

| Part | Choice |
| --- | --- |
| Image | `ghcr.io/pixelfed/pixelfed:v0.15.2`, pinned by digest. FrankenPHP on :8080, runs as www-data (UID 33), so the namespace is PSA `restricted`. The root filesystem stays writable: the entrypoint writes caches under the app directory. **The image's `frankenphp` binary carries the file capability `cap_net_bind_service`**, and under `restricted` the kernel refuses to run it (`exec: frankenphp: Operation not permitted`). An init container copies it, without the capability, into an `emptyDir`, and the web container's `PATH` finds that copy first. Port 8080 doesn't need the capability. |
| Processes | One pod with three containers from the same image: **web** (runs migrations and caches on start: `AUTORUN_*`), **worker** (`queue:work`: image processing, deliveries) and **scheduler** (`schedule:work`). One pod with `Recreate`, because they share a ReadWriteOnce volume. Health probes use `/api/service/health-check`; Laravel's `/up` returns 404 in this build. |
| Queue worker, not Horizon | Upstream's compose runs **Horizon**: a master, five supervisors and their workers, each a PHP process of ~82 MB. That came to **1.2 GB idle**, and it was OOM-killed at 768Mi and 1Gi. A single `php artisan queue:work` handles every queue Horizon would (`config/horizon.php`), in priority order, one job at a time. It's enough for a few users and uses ~55 MB. **There's no Horizon dashboard** at `/admin/horizon`. Opcache is also off for command-line PHP (`PHP_OPCACHE_ENABLE_CLI=0`), because each CLI process gets its own copy. On 2026-12-01 the whole stack used about 190 MiB: web 76, worker 53, scheduler 52, Valkey 10. |
| Media | 20Gi `ceph-rbd-ssd` volume `pixelfed-storage` at `storage/`: uploads, avatars, Passport keys. **Not backed up.** An init container copies the image's `storage/` skeleton into it, never overwriting. |
| Database | `pixelfed` in CloudNativePG **cluster00** through a `DatabaseRole` and a `Database` (`base/database.yaml`), as for Pocket ID. Covered by cluster00's snapshot and B2 backups. Sessions are in the database too. |
| Valkey | `valkey/valkey:9.1.4-alpine` for cache and queues. Append-only persistence on a 1Gi volume, so queued jobs survive a restart. `noeviction`, because evicting a queue key drops jobs. No password: a NetworkPolicy lets only Pixelfed's pod reach it. |
| Exposure | HTTPRoute on `traefik-public` (`overlays/olympians/route.yaml`). The tunnel's wildcard already covers `photos.brietzke.me`. |
| Mail | None (`MAIL_DRIVER=log`). Accounts come verified from Pocket ID, so nothing needs to send mail. |
| Settings | Environment variables in `base/config.yaml`. With `ENABLE_CONFIG_CACHE`, settings changed in the admin dashboard are stored in the database and override them. |

## Login: Pocket ID
- **Pixelfed's own OIDC support** (`PF_OIDC_*`, `config/remote-auth.php`). The login page gets a **"Sign-in with OIDC"** button that goes to `/auth/oidc/start`.
- **The first login creates the account**, named from `preferred_username` (lowercase letters and digits only; underscores are stripped) and marked email-verified. **Pixelfed doesn't check `OPEN_REGISTRATION` for this.** Anyone who can log in to the Pocket ID client gets an account. To limit who that is, set **Allowed user groups** on the client in Pocket ID.
- **Password signup is off** (`OPEN_REGISTRATION=false`). The username/password form still exists, but OIDC accounts get a random, unknown password.
- **The first account isn't an admin.** Log in once, then run `make admin ACCOUNT=<username>`.
- **Pocket ID client "Pixelfed":** confidential, callback `https://photos.brietzke.me/auth/oidc/callback`. Pixelfed sends the secret in the token request body (`client_secret_post`) and doesn't use PKCE. The client ID and secret are in Bitwarden.

## Secrets (Bitwarden, via `base/external-secrets.yaml`)
| Bitwarden secret | Use |
| --- | --- |
| `db/pixelfed-db-credentials/password` | The `pixelfed` role's password and Pixelfed's `DB_PASSWORD` |
| `pixelfed/pixelfed-secrets/APP_KEY` | Laravel's encryption key (`base64:…`). **Losing it** logs everyone out and breaks anything encrypted in the database |
| `pixelfed/pixelfed-secrets/PF_OIDC_CLIENT_ID`, `…/PF_OIDC_CLIENT_SECRET` | The Pocket ID client |

The DB password and `APP_KEY` were generated on 2026-12-01 and saved to Bitwarden with a one-off PushSecret (`updatePolicy: IfNotExists`), which was then deleted.

## Turning on federation
1. **Keep the domain.** It's part of every account's handle (`@user@photos.brietzke.me`). Changing `APP_DOMAIN` after federating breaks follows and identities.
2. In `base/config.yaml`, set `ACTIVITY_PUB` and `AP_REMOTE_FOLLOW` to `"true"`, commit, `kubectl -n pixelfed rollout restart deployment/pixelfed`, and `make instance-actor`.
3. **Check Cloudflare:** other servers deliver to `/users/*/inbox` and `/f/inbox` by signed POST. Bot Fight Mode or a WAF challenge on those paths would silently break federation.
4. **Expect storage growth:** remote avatars and thumbnails are cached on the media volume.

## Upgrading
Upstream says to back up before every upgrade. Migrations run automatically when the web container starts.
1. Take a cluster00 backup.
2. Change the digest in `base/pixelfed.yaml` (all four places). To find it: `docker buildx imagetools inspect ghcr.io/pixelfed/pixelfed:<tag>`.
3. Commit, then restart Pixelfed (`kubectl -n pixelfed rollout restart deployment/pixelfed`).

## Uninstalling
Removing the Application with its resources (repo README, "Removing a component") deletes the namespace's contents, **including the media volume**. It keeps the `pixelfed` database and role in cluster00 (both `retain`). To remove those too:
```sh
kubectl -n db exec cluster00-1 -c postgres -- psql -U postgres -c 'DROP DATABASE pixelfed'
kubectl -n db delete database pixelfed
```
Then set `ensure: absent` in `base/database.yaml`, apply it, and finally run `kubectl -n db delete databaserole pixelfed`.
