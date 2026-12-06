# kagent

[kagent](https://kagent.dev) 1.0.1 runs AI agents as Kubernetes resources (`Agent`, `AgentTemplate`,
`ModelConfig`, MCP tool servers). From 1.0 on, every agent runs on
**[Agent Substrate](https://github.com/kagent-dev/substrate)** 1.0.0, which runs it in a gVisor
sandbox inside a pooled worker pod and can snapshot and restore it. UI at
**https://kagent.faultycloud.xyz**, LAN only, with **no login**.

## What's deployed
Three Argo CD Applications, because each Helm release belongs in its own namespace:

| Application | Namespace | What |
| --- | --- | --- |
| `kagent-podcert` | `podcertificate-controller-system` | `substrate-podcert`: signs the mTLS certificates (`PodCertificateRequest`) and publishes their `ClusterTrustBundle`s |
| `kagent-substrate` | `ate-system` | `substrate-crds`, `substrate-atelet` (DaemonSet, privileged), `substrate` (API server, controller, identity server, router and egress gateways, RustFS snapshot store) |
| `kagent` | `kagent` | `kagent-crds`, `kagent` (controller, UI, MCP tool server), the `kagent-default` WorkerPool (gVisor workers) and the `kagent-default`, `claude-default` and `codex-default` Harnesses |

The charts come from `ghcr.io/kagent-dev/{kagent,substrate}/helm`. Those are OCI registries, which
kube-olympians `argocd/helm/values.yaml` declares as repositories. The setup follows kagent's
[1.x Helm install](https://kagent.dev/docs/kagent/1.x/setup/installation/).

The apps depend on each other: kagent's WorkerPool is a Substrate CRD, and both need the podcert
controller's certificates. They retry until those exist, so a fresh install converges by itself.

**Requirements:**
- **Kubernetes 1.37+**, for `PodCertificateRequest` and `ClusterTrustBundle`.
- **gVisor on the nodes.** The Talos `siderolabs/gvisor` extension is in `../proxmox-talos`
  (`talos_extensions`) and in Karpenter's template. Substrate's atelet also downloads its own
  pinned gVisor release (`SandboxConfig/gvisor-default`), so nodes need internet access to
  `storage.googleapis.com`.
- **User namespaces on the workers.** runsc creates one for each sandbox, and Talos sets
  `user.max_user_namespaces` to 0. Without the sysctl, every agent's golden build fails with
  `runsc create` / `fork/exec …: no space left on device`. `../proxmox-talos` `talos.tf`
  (`worker_userns_patch`) sets it to 11255 on the Terraform workers only. Karpenter's burst nodes
  don't have it (their `baseConfig` is in Bitwarden), so the WorkerPool keeps off them
  (`helm/kagent-values.yaml`).

## Models
| ModelConfig | Model | Notes |
| --- | --- | --- |
| `default-model-config` | Anthropic `claude-sonnet-5-5` | From the chart (`helm/kagent-values.yaml`). Prompt caching on |
| `anthropic-haiku` | Anthropic `claude-haiku-5-5` | Cheaper and faster (`kagent/modelconfigs.yaml`) |
| `ollama-gpt-oss` | `gpt-oss:latest` on the Mac Mini | Through `cassandra.ollama.svc` (components/cassandra). Nothing leaves the house, but it's weaker at long multi-step tool use. Works on the `kagent` harness only, not `claude` or `codex` |

An agent picks its model in its AgentTemplate (`spec.modelConfig.name`) and its runtime with
`spec.harnessRef` (`kagent-default` takes any model; `claude-default` Anthropic only).

## Code review
Every pull request on git.faultycloud.xyz, in any repository, current or future, gets an automated
review from **`review-bot`**. It covers correctness, performance and security:
- **Approved** when the agent's verdict is LGTM and it found nothing of high or medium severity.
  Low-severity suggestions are listed as optional.
- **Comment** with the list of suggested changes otherwise. It never requests changes, so a
  wrong call by the model can't block a merge.

It reviews when a PR is opened, reopened, or gets new commits (once per commit), and skips drafts.
A review takes about 10–60 s, plus the CI run in repos with the coverage workflow.

**How it works:**
1. Forgejo's **system webhook** (`pull_request` events) posts to the bridge at
   `http://code-review.kagent.svc.cluster.local:8080/webhook`. Forgejo only delivers there because
   kube-olympians `forgejo/helm/values.yaml` lists that host in `webhook.ALLOWED_HOST_LIST`.
2. **The bridge** (`code-review/bridge.py`, Python standard library on a pinned `python` image)
   checks the signature, fetches the diff and the changed files at the PR's head commit, and calls
   the agent over A2A.
3. **The agent** `code-reviewer` (`agents/code-reviewer.yaml`, Claude Sonnet 5.5) answers in a
   fixed JSON schema: verdict, summary, findings with category, severity, file, line and suggestion.
   It can **read** the repository through the Forgejo MCP server (below) but holds no credentials.
   A PR written to manipulate it can at most change its verdict, and the prompt tells it to report
   such attempts as security findings.
4. The bridge posts the review as `review-bot` (token scopes `write:repository` for reviews,
   `read:issue` for the coverage comments).

**Reading the repository:** `code-review/forgejo-mcp.yaml` runs
[gitea-mcp](https://gitea.com/gitea/gitea-mcp) 1.13.0 (Forgejo serves the Gitea API) in read-only
mode as RemoteMCPServer `forgejo`, with a second `review-bot` token scoped `read:repository`
(Bitwarden `kagent/forgejo-mcp/GITEA_ACCESS_TOKEN`, from `make code-review-mcp-secret`). The agent
gets six of its tools: `get_file_contents`, `get_dir_contents`, `get_repository_tree`,
`commit_read`, `pull_request_read`, `actions_run_read`. It uses them to find tests for the changed
code and callers it could break. Untested new logic in a repo that has tests is a **medium**
finding, so the PR isn't approved; in a repo with no tests at all it's low. The token sees what
`review-bot` sees: public repos, plus private ones it's added to. Sandbox tool calls leave through
Substrate's egress gateway, which the server's NetworkPolicy admits.

**Measured coverage (Python repos):** copy `code-review/templates/coverage.yml` to
`.forgejo/workflows/coverage.yml` in the repo. On each PR it runs `pytest --cov` and
[diff-cover](https://github.com/Bachmann1234/diff_cover), and posts which added or changed lines
the tests don't run as one PR comment, updated on each push. When a repo has that file, the bridge
holds the review until the comment for the head commit arrives, for up to 15 minutes
(`COVERAGE_WAIT`), and gives the report to the agent. Only comments by `forgejo-actions`
(`COVERAGE_AUTHORS`) count. If it never comes, the review goes ahead and says so.

Limits: about 200 kB of diff and 200 kB of full files per PR (files over 60 kB are sent only as
diff). Anything cut off is noted in the review.

**Approvals and branch protection:** `review-bot` isn't a collaborator anywhere, so its approval
doesn't count toward a protected branch's required approvals. To make it count, add it to the
repo (or org team) with write access, or to the branch's approvals whitelist.

**Setup (done 2026-12-06):** `make code-review-secrets` created the user and token, and pushed
`kagent/code-review/{FORGEJO_TOKEN,WEBHOOK_SECRET}` to Bitwarden. Forgejo's allowed host list was
changed and applied (`make helm` in kube-olympians `forgejo/`). `make code-review-webhook`
registered the system webhook (Site Administration → Webhooks → System webhooks). To turn reviews
off, deactivate or delete that webhook. `make code-review-rotate-token` replaces the bridge's
token (in Bitwarden too) and restarts it; then delete the old token under `review-bot`'s
applications.

**Tuning:** the review rules are the agent's `systemPrompt`. The budgets and the model label are
environment variables in `code-review/bridge.yaml`. To use the cheaper Haiku, set the template's
`modelConfig` to `anthropic-haiku`.

## Permissions
The MCP tool server (`kagent-tools`) has the chart's default **cluster-admin** role, so agents can
change anything. **Argo CD self-heal reverts** an agent's change to anything it manages, unless the
change is committed here. Anyone on the LAN who opens the UI can drive the agents, and through them
the cluster. To lock it down, set `kagent-tools.rbac.readOnly: true` in `helm/kagent-values.yaml`.

## Database
Database `kagent` in the CloudNativePG `cluster00` (`kagent/database.yaml`), covered by its backups.
kagent and Substrate share it, in schemas `kagent` and `substrate`. Each has a NOLOGIN owner role
and a read/write role, plus a login for each (`kagent_owner_user`, `kagent_readwrite_user`,
`substrate_owner_user`, `substrate_readwrite_user`). The logins `SET ROLE` after connecting.

Upstream's setup scripts create all of that (`db/`, pinned copies). CNPG's `DatabaseRole` can't
express the role memberships and default privileges. **`make db-setup`** runs both scripts on the
cluster00 primary as `postgres`. It's idempotent, and it re-sets the four passwords from Bitwarden.
Connections use `sslmode=require`, which is encrypted but doesn't verify the server: Substrate 1.0
can't mount cluster00's private CA.

## Secrets
Everything is in Bitwarden. `make bootstrap-secrets` generated it once (2026-12-06), with
`kubectl ate` v1.0.0, and pushed it through one-off PushSecrets (`bootstrap/pushsecrets.yaml`,
`updatePolicy: IfNotExists`). It ran in a temporary namespace, deleted afterwards.

| Bitwarden secret | Read by |
| --- | --- |
| `kagent/{service-dns,pod-identity,postgres}-ca-pool/pool` | podcert controller: CA pools (ED25519, 10 years) |
| `kagent/actor-id-ca-pool/pool`, `…/tls.crt` | Substrate API server (actor certificates); the root as `actor-id-ca-certs` for the egress gateway |
| `kagent/actor-id-jwt-pool/pool` | Substrate identity server (actor JWTs, ES256) |
| `kagent/egress-mitm-ca-pool/tls.crt`, `…/tls.key` | Egress gateway: intercepts agents' HTTPS (ECDSA P-256, 10 years). Without it every outbound HTTPS call fails. The controller also needs the CA as a `pool`, which the ExternalSecret rebuilds from these two |
| `db/kagent-db-credentials/{owner,readwrite}_password` | kagent's connection strings; `make db-setup` |
| `db/substrate-db-credentials/{owner,readwrite}_password` | Substrate's connection strings; `make db-setup` |
| `kagent/kagent-anthropic/ANTHROPIC_API_KEY` | Anthropic ModelConfigs. **Created by hand** |

The CA pools hold their private keys. The CAs are valid for ten years (`CA_VALIDITY`), not the CLI's
default of one, so they don't expire unnoticed. Replacing one means adding a CA to the pool's JSON
(`CAs[]`, `ActiveForSigning`). `kubectl ate` has no rotate command in 1.0.

RustFS keeps the chart's default credentials (`rustfsadmin`, `substrate/config.yaml`): the chart only
takes them as plain values. Its NetworkPolicy admits only the API server, atelet and the bucket Job.

**Rotating a DB password:** change it in Bitwarden, wait for the ExternalSecrets to refresh (up to an
hour; or annotate them `force-sync=$(date +%s)`), run `make db-setup`, then restart
`deploy/kagent-controller` (kagent) and `deploy/ate-api-server` (ate-system).

## Install (done 2026-12-06)
1. kube-olympians `argocd/`: the two OCI repositories in `helm/values.yaml`, then `make helm`.
2. `make bootstrap-secrets` (needs `kubectl-ate` v1.0.0: `KUBECTL_ATE=/path/to/kubectl-ate`).
3. The Anthropic key in Bitwarden as `kagent/kagent-anthropic/ANTHROPIC_API_KEY`.
4. Commit `apps/kagent*.yaml` and this directory. Argo CD creates the Database and ExternalSecrets.
5. `make db-setup` once `db/kagent-db-credentials` exists and the `kagent` database is applied.
   kagent and Substrate retry their DB connections until then.

On a rebuild, skip step 2 (Bitwarden has everything) and do 4 and 5. Restoring cluster00 from backup
brings the roles back; `make db-setup` is harmless either way.

## Upgrading
- **Order:** `substrate-crds` and `substrate-atelet` before the `substrate` release (Substrate's
  version skew policy), so in separate commits. kagent and Substrate versions go together: check
  kagent's install page for the matching Substrate version.
- **RustFS bucket Job:** delete the finished `rustfs-bucket-init` Job in `ate-system` before an
  upgrade that changes it. A Job's pod template can't be patched, and the sync fails otherwise.
- **The setup scripts** in `db/` come from the matching tags. Re-download them on an upgrade and run
  `make db-setup`.
- **0.x → 1.0** has no in-place upgrade, and 1.0 → 0.x isn't supported.
