# Cost centers: chargeback labels

Every namespace carries a **`cost-center`** label, and the Grafana dashboard **OpenCost / Cost centers (olympians)** groups cost by it (see `components/opencost`).

| Cost center | Namespaces |
| --- | --- |
| `brietzke` | `brietzke-me` (site), `mirotalk` (video), `pocket-id` (auth), `chatto` (chat) |
| `platform` | everything else: Kubernetes and Talos system namespaces, Cilium, Rook/Ceph, Traefik, cert-manager, CloudNativePG and `db`, cloudflared and `whoami`, Forgejo, Harbor, monitoring, OpenCost, RabbitMQ (`rabbitmq-system`, `rabbitmq`), `ollama` (the Mac Mini's Ollama, `cassandra`), kagent (`kagent`, `ate-system`, `podcertificate-controller-system`) |

Deployed by Argo CD (`apps/cost-centers.yaml`, automated sync, prune and self-heal). Moved here from kube-olympians `cost-centers/` on 2026-12-02.

| Task | How |
| --- | --- |
| Change labels or allowed values | Edit and commit here; Argo CD applies it |
| Show every namespace's cost center | `kubectl get namespaces -L cost-center` (an empty column means unlabeled) |

## Where the label lives
- **Namespaces a component creates** (in kube-olympians or here) carry it in their own manifest (for example kube-olympians `brietzke-auth/base/namespace.yaml`), so it's set the moment the namespace is created.
- **Namespaces nothing creates** are listed in `namespaces.yaml`: Kubernetes' own, Cilium's, upstream installers' (`cert-manager`, `cnpg-system`) and the Helm-route `rook-ceph` and `traefik`. These are **partial** objects, applied server-side by Argo CD. This component owns only the `cost-center` label, so it never fights Helm, Talos or the owning component, and they never remove it.
- **They can't be deleted from here.** Each carries `argocd.argoproj.io/sync-options: Prune=false,Delete=false`, so removing an entry, or deleting the Application, leaves the namespace alone. Argo CD only stops tracking it; the label stays until removed by hand. Keep that annotation on any entry you add.
- The Application uses **ServerSideDiff**, which compares the partial objects correctly against the full live namespaces.

## More specific labels
The label can also go on a **pod** (pod template labels) or a **PVC**, and the more specific one wins:

| Cost | Charged to |
| --- | --- |
| Compute (CPU and memory requests) | the pod's `cost-center`, else its namespace's, else `unallocated` |
| Storage (PV size × price) | the PVC's `cost-center`, else the claim namespace's, else `unallocated` |

- **Pod labels** reach Prometheus through OpenCost (`kube_pod_labels`). **PVC labels** come from kube-state-metrics, whose allowlist in `components/monitoring/helm/values.yaml` permits only `cost-center` on PVCs.
- **Idle capacity** (node cost minus allocated compute) is shown on its own line and isn't shared out to cost centers.
- **`unallocated`** should stay at $0. If it doesn't, something is unlabeled: `kubectl get namespaces -L cost-center`.

## Allowed values and the warn-only policy
`policy/` installs a **ValidatingAdmissionPolicy**, `cost-center-label`, that checks every Namespace create and update:

| Namespace | Result |
| --- | --- |
| no `cost-center` label | warning: `namespace X has no cost-center label ... add cost-center: <one of brietzke, platform>` |
| a value that isn't allowed, e.g. `platfrom` | warning: `namespace X has cost-center=platfrom, which is not in ConfigMap kube-system/allowed-cost-centers ...` |
| an allowed value | nothing |

- **It never blocks anything.** The binding's actions are `Warn` and `Audit` only, deliberately with no `Deny`, and `failurePolicy: Ignore` lets requests through if the policy itself errors. Warnings show in `kubectl` and Helm output; `Audit` also records them in the API server's audit log.
- **Allowed values** are the keys of ConfigMap `kube-system/allowed-cost-centers` (`policy/allowed-cost-centers.yaml` here); each key's text is just a note. The policy reads the ConfigMap live.
- **Only namespaces are checked.** Pod and PVC labels aren't, and running workloads are never affected.
- **Expect a warning from Helm's `--create-namespace`** (the Helm routes for traefik and cert-manager), which creates the namespace unlabeled. Then add it to `namespaces.yaml` here.
- Turn it off by removing the binding from `policy/validating-admission-policy.yaml` (deleting it with kubectl only lasts until Argo CD self-heals).

## Adding a cost center
1. Add the value as a key in `policy/allowed-cost-centers.yaml`, for example `eng-web: "what it's for"`, and commit.
2. Label with it, for example `cost-center: eng-web`. For a new namespace, put the label in its manifest. For a namespace no component creates, add it to `namespaces.yaml` (with the Prune/Delete annotation) and commit.

The dashboard picks up new values automatically, with no change needed.
