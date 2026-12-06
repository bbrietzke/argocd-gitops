# Karpenter on Proxmox

[Karpenter](https://karpenter.sh) with [karpenter-provider-proxmox](https://github.com/sergelogvinov/karpenter-provider-proxmox) (chart 0.7.1, provider v0.17.0, CRDs `v1alpha1`) adds Talos worker VMs on pve0–pve2 when pods are pending, and removes them when they're empty or underused. The two Terraform workers from `kube-olympians' sibling `../proxmox-talos`` stay as the stable base. Karpenter only bursts on top of them.

Deployed by Argo CD (`apps/karpenter.yaml`, automated sync, prune and self-heal): the provider chart from `ghcr.io/sergelogvinov/charts` (an OCI Helm repository declared in kube-olympians `argocd/helm/values.yaml`), `helm/values.yaml`, and `base/`. Moved here from kube-olympians `karpenter/` on 2026-12-02. Needs, on kube-olympians Makefiles: external-secrets (Bitwarden) and ceph-external.

| Task | How |
| --- | --- |
| Upgrade the chart | Bump `targetRevision` in `apps/karpenter.yaml` (and the version notes here) |
| Change the template, NodeClass or NodePool | Edit `base/` and commit. A new template image URL downloads to every host first (about a minute) |
| Remove | **First** delete `base/nodepool.yaml` from the kustomization and commit, and wait until Karpenter has drained and deleted its VMs (`kubectl get nodeclaims` empty). Only then remove the rest as in the repo README ("Removing a component"). With the finalizer, deleting the Application removes the controller and its CRDs in no particular order, which could leave VMs running on Proxmox if NodeClaims were left |

## How a node is made
1. A pod is pending. Karpenter picks an instance type from NodePool `burst` and creates a NodeClaim, e.g. `burst-r4m5x`.
2. The provider full-clones that host's `talos` template (VMs 1000–1002) into a new VM: VMID from 20000, named after the NodeClaim, boot disk 32Gi on `pool-ssd`. Placement is `Balanced` across the hosts.
3. It renders `base/talos-user-data.yaml` and attaches it as a nocloud CD-ROM. The result is the cluster's worker config (`.Values.baseConfig`) plus three settings for this VM:
   - `HostnameConfig` set to the NodeClaim name. Karpenter needs node name = VM name = NodeClaim name.
   - kubelet `providerID: proxmox://proxmox-home/<vmid>`. This is how Karpenter matches the Node to its NodeClaim, so **no Proxmox cloud controller manager is needed** and the Terraform nodes are untouched.
   - kubelet `registerWithTaints: karpenter.sh/unregistered`. Karpenter removes it after syncing the NodePool's labels and taints.
4. Talos boots, joins the cluster and the pod schedules. In testing this took about 100 s from pending pod to Running.

Karpenter only manages nodes that have a NodeClaim. The control plane and the Terraform workers have no provider ID and are never touched.

## Pieces
| Object | What |
| --- | --- |
| `ProxmoxTemplate/talos` | Talos v1.14.7 nocloud qcow2 from Image Factory, the same schematic as `../proxmox-talos` (`b86d4f95…`: qemu-guest-agent, iscsi-tools, nfs-utils, gvisor). The image goes to `local` (the only storage with `import` content) and the template disk to each host's `local-lvm`. Changing the URL drifts every Karpenter node onto the new image. **Bump it together with `talos_version` / the schematic in `../proxmox-talos`** |
| `ProxmoxNodeClass/talos` | Region `proxmox-home`, boot disk 32Gi on `pool-ssd`, cdrom metadata from Secrets `karpenter-talos-templates` (template, in git) and `karpenter-talos-values` (Bitwarden) |
| `NodePool/burst` | Instance family `s1` (1 vCPU : 4 GiB, the Terraform workers' shape) with 2 or 4 vCPUs, on-demand. **Limit 16 vCPU / 64 GiB** in total. Consolidation `WhenEmptyOrUnderutilized` after 5m; nodes expire after 30 days |
| Controller | Deployment in `kube-system`. Its affinity keeps it off Karpenter's own nodes, so it runs on the control plane or a Terraform worker |

**Keep the kubelet image in `base/talos-user-data.yaml` in step with the cluster's Kubernetes version** (`ghcr.io/siderolabs/kubelet:v1.37.0` now). It isn't part of `baseConfig`.

## Metrics
The controller serves Prometheus metrics on `:8080/metrics`. `metrics.enabled` in `helm/values.yaml` only names the port. The chart has no ServiceMonitor, so `base/podmonitor.yaml` scrapes it every 30s as job `kube-system/karpenter`.

They feed the **Karpenter** row of Grafana's **Capacity / Nodes (olympians)** dashboard (`components/monitoring/hack/gen-capacity-dashboard.py`):
- burst CPU and memory against the NodePool's limits
- NodeClaims created against nodes registered, which makes the spare-NodeClaim issue below visible
- removals by reason
- pods waiting for a node, and pod bind time
- Proxmox API calls and errors

- **Counters restart from zero** whenever the controller restarts, for example on a Helm upgrade.
- **The first event of each kind after a restart goes uncounted.** Karpenter only creates a counter series when its event first happens, and Prometheus's `increase()` can't see the jump from "no series" to 1. That includes each new removal reason. Tested on 2026-12-01, right after a restart: one launch-and-removal cycle created 2 NodeClaims and registered 1 node, but the graphs showed 1 and 0. The "never became nodes" tile is still right, because it's a difference and both counts miss the same first event.
- **Bind time:** the p99 time from pod creation to bound was 115 s, with the test pod Running after 101 s.
- `NodeClaimNotFoundError` on Delete or Get is harmless: the VM was already gone.

## Proxmox access
Created 2026-11-30 through the Proxmox API (equivalent `pveum`):
```sh
pveum role add Karpenter -privs "Datastore.Allocate Datastore.AllocateSpace Datastore.AllocateTemplate Datastore.Audit Mapping.Audit Mapping.Use Sys.Audit Sys.AccessNetwork SDN.Audit SDN.Use VM.Audit VM.Allocate VM.Clone VM.Config.CDROM VM.Config.CPU VM.Config.Memory VM.Config.Disk VM.Config.Network VM.Config.HWType VM.Config.Cloudinit VM.Config.Options VM.PowerMgmt"
pveum user add kubernetes@pve
pveum aclmod / -user kubernetes@pve -role Karpenter
pveum user token add kubernetes@pve karpenter -privsep 1
pveum aclmod / -token 'kubernetes@pve!karpenter' -role Karpenter
```
A privilege-separated token gets the intersection of the user's and the token's ACLs, hence both. The provider logs "credentials are not root@pam": that only means it leaves CPU affinity and hugepages to Proxmox, which we don't use.

The API URL is pve0 only (`https://192.168.3.11:8006`). While pve0 is down, Karpenter can't add or remove nodes; existing nodes keep running.

## Secrets (Bitwarden, via `base/external-secrets.yaml`)
| Bitwarden secret | Becomes |
| --- | --- |
| `kube-system/karpenter-provider-proxmox/token_secret` | `config.yaml` in Secret `karpenter-provider-proxmox` (templated with URL, token ID and region) |
| `kube-system/karpenter-talos-values/baseConfig` | Secret `karpenter-talos-values`, key `baseConfig` |

`baseConfig` is this cluster's Talos worker config **minus its `HostnameConfig` and `KubeletConfig` documents** (the template supplies both). It holds the join tokens and CA certificates, so treat it like the kubeconfig. **After a cluster rebuild it must be regenerated**, or new VMs try to join the old cluster:
```sh
talosctl -n <terraform worker IP> get machineconfig v1alpha1 -o jsonpath='{.spec}' \
  | python3 -c 'import sys,yaml; d=[x for x in yaml.safe_load_all(sys.stdin) if x and x.get("kind") not in ("HostnameConfig","KubeletConfig")]; sys.stdout.write(yaml.safe_dump_all(d,sort_keys=False))' > base.yaml
# check: append the two documents from base/talos-user-data.yaml with sample values, then
#   talosctl validate --mode cloud --strict -c <that file>
# then put base.yaml's contents into the Bitwarden secret above and delete base.yaml.
```

## After a cluster rebuild
1. Regenerate `baseConfig` (above) and push it to Bitwarden. Argo CD reinstalls the rest; force the ExternalSecret to sync (`kubectl -n kube-system annotate externalsecret karpenter-talos-values force-sync=$(date +%s) --overwrite`) if it ran before the new value was in.
2. The templates on Proxmox (VMs 1000–1002) survive a rebuild, and a fresh install reuses them.

Done 2026-11-30 after the rebuild onto pod CIDR `10.254.0.0/20`. A burst node joined with pod range `10.254.3.0/24` within 141 s, and consolidation removed it and its VM afterwards.

Done again 2026-11-30 after a Talos reinstall (Proxmox untouched: token and templates still worked). Without `bws` on the laptop, `baseConfig` was saved to Bitwarden with a one-off PushSecret (`updatePolicy: Replace`, `deletionPolicy: None`) from a temporary Secret in `kube-system`. The value synced back through `karpenter-talos-values` matched by sha256, and then the PushSecret and temporary Secret were deleted. A pinned pod was Running on a burst node after 101 s. The spare NodeClaim showed up again.

## Spike, 2026-11-30
Tested with a pod pinned to `burst` (`nodeSelector karpenter.sh/nodepool: burst`), while the NodePool carried a spike taint so nothing else could land there. The taint was removed afterwards the same day, so `burst` now takes any pending pod that doesn't fit on the Terraform workers:
- **Scale-up.** VM 20000 was cloned on pve0 and joined as `burst-r4m5x` (`s1.2VCPU-8GB`, Talos v1.14.7, provider ID `proxmox://proxmox-home/20000`), with the pod Running after 101 s.
- **Scale-down.** An empty node was tainted, drained and deleted 5 min after going idle, and its VM was destroyed. After the test pod was deleted, the last node went the same way. No VMs or per-VM cloud-init ISOs were left on Proxmox.
- **Open: a spare node.** Karpenter launched a second, unneeded node (`burst-4rt7l`) 30 s after the first one registered but before it was initialized. Consolidation removed it, but it cost a VM for ~7 minutes. Not yet explained: the real allocatable was slightly below Karpenter's estimate (memory 7.27 vs 7.46 GiB) but still had room for the pod. **Reproduced** on the rebuilt cluster the same day (two NodeClaims for one pinned pod), so it's systematic, not a fluke.
- **Cosmetic.** The provider mangles dots in `imageName` (stored as `talos-v1-1443…2.14.7-…qcow2`).
