# brietzke.me: the website

The Hugo site at **https://brietzke.me** (apex only, public only), built from the
`brietzke-me/website` Forgejo repo. Its Forgejo Actions job builds an nginx-unprivileged image and
pushes it to Harbor (`harbor.faultycloud.xyz/brietzke-me/website:<sha12>`).

Deployed by Argo CD (`apps/brietzke-website.yaml`, automated sync, prune and self-heal) from
`overlays/olympians`. Moved here from kube-olympians `brietzke-website/` on 2026-12-02.

| Task | How (from `components/brietzke-website/`) |
| --- | --- |
| Deploy a new build | `make deploy TAG=<sha12>`: sets the tag in `overlays/olympians`, commits and pushes. Argo CD rolls it out within about 3 minutes, or at once with Refresh in the UI |
| Roll back | `make deploy TAG=<older sha12>`, or `git revert` the deploy commit |

## Design
- **2 replicas**, spread across nodes, with a PodDisruptionBudget of `minAvailable: 1`.
- **Public only:** the HTTPRoute is on `traefik-public` (Cloudflare tunnel). The namespace isn't
  labeled for the LAN Gateway, so LAN clients go through Cloudflare like everyone else.
- **Rate limit:** a Traefik Middleware (`base/ratelimit.yaml`) allows 5 requests/second across all
  visitors with a burst of 20, enough for one page view in one go. Over the limit gets 429.
- **Pod Security `restricted`**, read-only root filesystem, `/tmp` in memory.
- **Needs** (on kube-olympians Makefiles): traefik (public Gateway), cloudflared, and Harbor for the image.
