# OpenCost: what the cluster would cost

[OpenCost](https://github.com/opencost/opencost) (chart 2.5.35, app 1.121.5, pinned in `apps/opencost.yaml`) allocates cluster cost to namespaces, pods and nodes. It reads usage from kube-prometheus-stack's Prometheus and **exports its own cost metrics back to Prometheus**, which a Grafana dashboard displays.

| Where | What |
| --- | --- |
| Grafana → **OpenCost / Cluster cost (olympians)** | Monthly cluster, allocated, idle and storage cost; cost per namespace; cost per node |
| Grafana → **OpenCost / Cost centers (olympians)** | Chargeback: cost per `cost-center` label (pod/PVC label, else namespace label, else `unallocated`), idle shown separately, and a cost-center × namespace table. See `components/cost-centers/README.md` |
| https://opencost.faultycloud.xyz | OpenCost's own UI and API (`/model/allocation/compute?window=1d&aggregate=namespace`). LAN only, no login |

Deployed by **Argo CD** (`apps/opencost.yaml`) since 2026-12-01; before that, by the `opencost/` Makefile in [kube-olympians](https://github.com/bbrietzke/kube-olympians). Needs `monitoring` (kube-olympians) for Prometheus and Grafana.

| Task | How |
| --- | --- |
| Change prices or chart settings | Edit `helm/values.yaml` and commit. Argo CD applies it, but **OpenCost only reads new prices after a restart**: `kubectl -n opencost rollout restart deployment/opencost` |
| Upgrade the chart | Change `targetRevision` in `apps/opencost.yaml` and commit |
| Regenerate the dashboards | Edit `hack/gen-dashboard.py`, run `python3 components/opencost/hack/gen-dashboard.py` (writes both ConfigMaps in `base/`), commit |
| Remove | Add the resources finalizer (`kubectl -n argocd patch application opencost --type merge -p '{"metadata":{"finalizers":["resources-finalizer.argocd.argoproj.io"]}}'`), then delete `apps/opencost.yaml` and commit (README: "Removing a component") |

## Prices: cloud-equivalent
`helm/values.yaml` → `customPricing.costModel` holds **AWS EC2 `us-east-1`** prices (since 2026-12-01; before that, OpenCost's GCP `us-central1` defaults). The figures answer **"what would these workloads cost on AWS"**, not the home bill.

| Resource | On-demand | Spot (burst nodes) | ≈ on-demand per month (×730 h) |
| --- | --- | --- | --- |
| CPU | $0.036750 per vCPU-hour | $0.017263 | $26.83 per vCPU |
| RAM | $0.003637 per GiB-hour | $0.001533 | $2.66 per GiB |
| GPU | $0.3208 per GPU-hour | | (no GPUs at the moment) |
| Storage | $0.00010959 per GiB-hour, one price for every StorageClass | | $0.08 per GiB |
| Egress | $0.01 per GiB between zones, $0.02 between regions, $0.09 to the internet | | |

**Where the numbers come from** (AWS's public price data, fetched 2026-12-01):
- **CPU and RAM.** EC2 sells bundles, so the c7i, m7i and r7i `.xlarge` prices are split into a per-vCPU and a per-GiB rate. All three have 4 vCPU, with 8, 16 and 32 GiB: $0.1785, $0.2016 and $0.2646 an hour. The fit reproduces all three within 1.8%. 7i is the current mainstream Intel generation. For one 4 vCPU / 16 GiB worker per month, other families give: 8i $157, 7i $150, 6i $143, Graviton 7g $121.
- **Spot.** The same fit on that day's spot prices: $0.0839, $0.0897 and $0.1194.
- **GPU.** g4dn.xlarge (one T4) minus its 4 vCPU and 16 GiB.
- **Storage.** EBS gp3. **Egress:** EC2 data transfer list prices.
- **Caveat:** the workers run on a Xeon E5-2680 v3 (Haswell, 2014), and a 7i vCPU is much faster. This prices the same number of vCPUs, not the same performance. The 6i fit is the lower bound.

**Spot pricing for Karpenter.** OpenCost charges `spotCPU`/`spotRAM` for nodes that carry the label in `spotLabel` with the value in `spotLabelValue` (custom provider, `Features()` in `customprovider.go`). Here that's `karpenter.sh/nodepool=burst`, so Karpenter's burst nodes are priced as spot and everything else as on-demand. The NodePool itself stays `on-demand`, so provisioning doesn't change. Only one label and value is possible. If a second NodePool should also be spot, set a shared label in both NodePools' `template.metadata.labels` and use that as `spotLabel`.

**Don't use the chart's example `costModel`** (CPU 1.25, RAM 0.50, storage 0.25). OpenCost's docs say it gives "substantially higher" costs: about 40× CPU and 4,500× storage. To price the real home cost, replace these four numbers with your hardware amortisation plus electricity per vCPU, GiB and GiB of storage, then commit **and** run `kubectl -n opencost rollout restart deployment/opencost`. OpenCost doesn't reload the pricing ConfigMap on its own; until it restarts, it keeps exporting the old prices.

The figures below are from before the switch to EC2 prices (GCP defaults).

**On 2026-11-25** the dashboard showed:
- **Cluster:** about $4,630/month. Each worker is about $1,497/month (48 vCPU, ~125 GiB); zeus is about $140/month.
- **Allocated compute:** about $544/month, of which `rook-ceph` is about $388.
- **Idle compute:** about $4,086/month.
- **Storage:** about $15/month.

Most of the cluster is idle capacity.

## How it's wired
- **Reading:** from `kube-prometheus-stack-prometheus.monitoring.svc.cluster.local:9090`.
  - **Gotcha:** the chart's `clusterName` is used as the **DNS domain** in that URL. It must stay `cluster.local`. Setting it to `olympians` produced `…svc.olympians`, which doesn't resolve. The cluster's name in cost data is `exporter.defaultClusterId: olympians`.
- **Exporting:** a ServiceMonitor scrapes `opencost:9003/metrics` every 1m with `honorLabels: true`, as OpenCost recommends. The metrics keep their workload `namespace`, `pod` and `node` labels, which the per-namespace panels need. Metrics include `node_{cpu,ram,total}_hourly_cost`, `pv_hourly_cost`, `container_cpu_allocation` and `container_memory_allocation_bytes`.
- **Dashboards:** generated by `hack/gen-dashboard.py` into `base/grafana-dashboard.yaml` and `base/grafana-dashboard-cost-centers.yaml`, ConfigMaps labeled `grafana_dashboard: "1"`. The Grafana sidecar loads those from any namespace. Their queries:
  - **deduplicate with `max by (…)`**, because after an OpenCost restart the old pod's series linger for Prometheus's 5-minute lookback and would double every cost
  - **price storage on each PV's size**, mapped to the claim's namespace through `kube_persistentvolume_claim_ref`
- **Pod Security `restricted`:**
  - The exporter runs as UID 1000 with a read-only root filesystem.
  - **The UI must run as 1001:1000**, the owner of `/var/www` and `/etc/nginx` in its image. Its entrypoint rewrites files there with `sed` and crashes with "Permission denied" as UID 1000.

**Cost centers on 2026-11-26:** `platform` about $559.69/month, `brietzke` about $2.24/month, `unallocated` $0. Idle capacity, about $4,083/month, is shown separately. The cost-center totals ($561.93, including $15.04 of storage) plus idle add up to cluster cost ($4,630, compute only) plus storage.
