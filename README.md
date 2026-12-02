# olympians GitOps

What [Argo CD](https://argocd.faultycloud.xyz) deploys to the **olympians** cluster. Argo CD itself is
installed from [github.com/bbrietzke/kube-olympians](https://github.com/bbrietzke/kube-olympians)
(`argocd/`), and its root Application deploys every manifest in `apps/` here ("app of apps").

| Directory | What |
| --- | --- |
| `apps/` | One Argo CD `Application` per component. Adding a file here deploys it; deleting it removes the component (prune). |
| `components/<name>/` | The component's manifests: kustomize bases, Helm values, its README. |

## The boundary
**Here:** components that can be rebuilt from git without ordering tricks, and that Argo CD
doesn't need in order to run.

**Not here, on `kube-olympians` Makefiles:** Argo CD and everything it depends on: Cilium,
ceph-external, external-snapshotter, external-secrets, cert-manager, Traefik, CloudNativePG
(cluster00), Pocket ID (`brietzke-auth`), and **Forgejo**. Argo CD reads this repo from Forgejo, so
Forgejo can't be managed from here.

## Conventions
- **Helm components** use a multi-source Application: the chart from its upstream repository,
  pinned to a version, plus `$values/components/<name>/helm/values.yaml` from this repo.
- **Server-side apply** (`ServerSideApply=true`), as the Makefiles did, so large CRDs fit.
- **Automated sync with prune and self-heal.** Change things by committing here, not with kubectl:
  Argo CD reverts manual edits.
- **`app.kubernetes.io/managed-by: argocd`** on everything a component's kustomization renders
  (kube-olympians uses `kustomize`). Change it when moving a component. Chart-rendered resources
  keep the chart's own `Helm`, because Argo CD renders charts with `helm template`.
- **Secrets** stay in Bitwarden. Components carry ExternalSecrets, never secret values.
- **Pods don't restart when a ConfigMap or Secret changes**, the same as before. Restart them by
  hand (`kubectl rollout restart`) until a reloader is added.
- **Moving a component here from kube-olympians:** copy it, add its Application, check that Argo CD
  shows it Synced with no changes, then delete it from kube-olympians. A Helm-installed component
  also needs its Helm release records deleted (`kubectl -n <ns> delete secret -l owner=helm,name=<release>`).
  Otherwise a later `helm uninstall` would delete what Argo CD now manages.

## Experiments
An Application can track another branch (`targetRevision: <branch>`) to try something out
without touching `main`.
