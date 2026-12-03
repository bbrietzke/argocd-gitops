# Kyverno: policy engine

[Kyverno](https://kyverno.io) (chart 3.10.0, app v1.20.0, pinned in `apps/kyverno.yaml`) validates,
mutates and generates Kubernetes resources and cleans them up, as described by policy resources. It
runs as admission webhooks plus background controllers.

Deployed by **Argo CD** (`apps/kyverno.yaml`): the chart, `helm/values.yaml`, `base/` (the namespace)
and `policies/` (sync wave 1, after the chart, so the admission controller is up to validate them).

## Policies
Everything is **Audit only**: nothing is blocked or changed. Kyverno registers resource webhooks only
for what its policies match.

| Policy | What |
| --- | --- |
| `verify-brietzke-me` (ImageValidatingPolicy) | Pods in the `brietzke-me` namespace using `harbor.faultycloud.xyz/brietzke-me/*` images must be signed with the brietzke-me cosign key (key-based, so the transparency log and SCT checks are skipped). Checked at admission only (no background scan). `failurePolicy: Ignore`, and `mutateDigest`/`verifyDigest` off: Kyverno's default rewrites image tags to `tag@digest`, which makes Argo CD see drift and self-heal in a loop. Signatures are fetched from Harbor anonymously, which works because the project is public. Making it private needs registry credentials for Kyverno. Results: `kubectl -n brietzke-me get policyreports` |

| Task | How |
| --- | --- |
| Add a policy | Add the manifest to `policies/` and its `kustomization.yaml`, and commit. Start with `validationActions: [Audit]` and check the PolicyReports before you switch to `Deny`. Set `failurePolicy: Ignore` unless it must block (Kyverno defaults to `Fail`), and for image policies turn `mutateDigest` off (see below) |
| See what policies report | `kubectl get policyreports -A`, `kubectl get clusterpolicyreports` |
| Change settings | Edit `helm/values.yaml` and commit |
| Upgrade the chart | Change `targetRevision` in `apps/kyverno.yaml` and commit. Read the release notes first: Kyverno's upgrades often change CRDs and policy APIs |
| Remove | Add the resources finalizer, then delete `apps/kyverno.yaml` (top-level README: "Removing a component"). The chart's pre-delete hooks remove Kyverno's webhooks. If they don't run, delete the `kyverno-*` ValidatingWebhookConfigurations and MutatingWebhookConfigurations by hand, or a `Fail` webhook with no backend blocks every write it matches |

## Policy APIs: use `policies.kyverno.io`
**Kyverno 1.20 no longer enforces the old `kyverno.io/v1` types** (`ClusterPolicy`, `Policy`,
`CleanupPolicy`, `ClusterCleanupPolicy`, `PolicyException`). Their APIs can still be read and listed,
but those policies don't run. Write the CEL-based types from `policies.kyverno.io` instead:
`ValidatingPolicy`, `MutatingPolicy`, `GeneratingPolicy`, `ImageValidatingPolicy`, `DeletingPolicy`
and `PolicyException`. Most examples online still use `ClusterPolicy`. See
https://kyverno.io/docs/guides/migration-to-cel/.

The chart's `check-legacy-policies` hook Job (PreSync) fails the sync if any old-type policy is
found on the cluster.

## Design

| Part | Choice |
| --- | --- |
| Namespace | `kyverno`, Pod Security `restricted`. Every Kyverno pod, hook Job and test pod meets it (checked against the rendered chart). `cost-center: platform` |
| Webhook scope | `kube-system` (the chart default) and **`argocd`** are excluded, along with `kyverno` itself. A broken policy can't block Argo CD, so the fix can still be synced |
| Replicas | One per controller (the chart default). **Before you add any `Deny` policy with `failurePolicy: Fail`**, raise `admissionController.replicas` to 3 (Kyverno's HA recommendation) and set `admissionController.podDisruptionBudget.enabled: true`. With one replica, writes that the policy matches fail while that pod restarts or reschedules |
| Metrics | ServiceMonitors for all four controllers. kube-prometheus-stack scrapes them (it picks up every ServiceMonitor) |
| Dashboard | The chart's Grafana dashboard, as a ConfigMap labeled `grafana_dashboard: "1"` |
| Argo CD | `ServerSideApply=true` (Kyverno's CRDs are too large for client-side apply) and `ServerSideDiff=true`, as Kyverno's Argo CD notes recommend |

**Helm hooks under Argo CD.** `check-legacy-policies` (pre-install/upgrade) runs as PreSync and
`migrate-resources` (post-upgrade) as PostSync, so both run on every sync. They're read-only or
idempotent. `rm-webhooks` and `scale-to-zero` are pre-delete hooks. The chart's `helm test` pods
aren't run.

## Not done yet
- **Kubernetes 1.37 hasn't been checked against Kyverno 1.20's compatibility matrix.** The chart
  only requires `>=1.25`. Check https://kyverno.io/docs/installation/#compatibility-matrix.
- **Hide reports from Argo CD.** Kyverno creates `EphemeralReport` and `PolicyReport` objects. Argo CD
  shows them under the Application that owns the reported resource, and every scan makes them change.
  Kyverno's docs suggest adding them to `resource.exclusions` in `argocd-cm` (kube-olympians `argocd/`):
  ```yaml
  - apiGroups: ["reports.kyverno.io"]
    kinds: ["EphemeralReport", "ClusterEphemeralReport"]
  - apiGroups: ["wgpolicyk8s.io"]
    kinds: ["PolicyReport", "ClusterPolicyReport"]
  ```
- `cost-centers` uses a ValidatingAdmissionPolicy for its namespace-label check. It could become a
  Kyverno policy, but it doesn't need to.
