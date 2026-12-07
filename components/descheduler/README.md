# Descheduler: rebalance pods across the workers

The scheduler only places a pod when it's created, so after a drain, an upgrade or a worker
replacement the pods stay piled onto whichever worker was up (2026-12-07: 71 pods on one worker,
17 on the other). [Descheduler](https://github.com/kubernetes-sigs/descheduler) (chart 0.37.0,
app v0.37.0, pinned in `apps/descheduler.yaml`) evicts pods from the busier worker so the scheduler
places them again.

Deployed by Argo CD (`apps/descheduler.yaml`): the chart and `helm/values.yaml`, into `kube-system`.
It runs as a **CronJob every 20 minutes**. Nothing else depends on it.

## What it does
- **Only the Terraform workers** (`node-role.kubernetes.io/worker`, set by kube-olympians
  `make worker-roles`). The control plane and Karpenter's burst nodes are not considered: Karpenter
  consolidates its own nodes. Evicted pods can still be rescheduled onto a burst node.
- **LowNodeUtilization, against the average.** A worker more than 5 points above the workers'
  average in CPU requests, memory requests or pod count gives up pods; one more than 5 points below
  it in all three receives them. Fixed thresholds wouldn't work here: both workers are usually busy.
- **RemoveDuplicates / topology spread:** replicas of one workload are spread across the workers,
  and declared `topologySpreadConstraints` are enforced.
- **Guard rails:** at most 10 evictions per node per run; only pods that fit on another node
  (`nodeFit`); never pods with PVCs, bare pods, DaemonSet pods, system-critical pods, or anything in
  `kube-system` and `argocd`, or annotated `prefer-no-eviction`. Evictions respect PodDisruptionBudgets.

## Tasks
| Task | How |
| --- | --- |
| See what a run did | `kubectl -n kube-system logs job/<latest descheduler job>` (`kubectl -n kube-system get jobs -l app.kubernetes.io/name=descheduler`) |
| Run it now | `kubectl -n kube-system create job --from=cronjob/descheduler descheduler-manual` |
| Pause it | Set `suspend: true` in `helm/values.yaml` and commit |
| Keep a pod where it is | Annotate the pod template `descheduler.alpha.kubernetes.io/prefer-no-eviction: ""` (made mandatory by `noEvictionPolicy`). Not `descheduler.alpha.kubernetes.io/evict`: that one *forces* eviction past every protection |
| Upgrade | Bump `targetRevision` in `apps/descheduler.yaml` and the versions here |
