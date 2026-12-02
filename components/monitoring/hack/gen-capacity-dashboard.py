#!/usr/bin/env python3
"""Generate the capacity-planning Grafana dashboard as a ConfigMap (picked up by the
kube-prometheus-stack Grafana sidecar, label grafana_dashboard=1, any namespace):

  base/grafana-dashboard-capacity.yaml   Capacity / Nodes (olympians)

Re-run after editing, then commit; Argo CD applies it:
  python3 components/monitoring/hack/gen-capacity-dashboard.py

Two views of how full a node is:
- Requests: what pods asked for, which is what the scheduler (and Karpenter) packs nodes by. A node
  at 100% CPU requests takes no new pod that requests CPU, however idle it is. This is the number that
  runs out first, so the projections use it.
- Usage: what pods actually use (cAdvisor working set and CPU rate). Usage far below requests means
  requests are oversized; memory usage above requests risks eviction under pressure.

Notes on the queries:
- Requests come from kube-prometheus-stack's recording rules
  cluster:namespace:pod_{cpu,memory}:active:kube_pod_container_resource_requests: kube-state-metrics
  only and Pending/Running pods only. Raw kube_pod_container_resource_requests double-counts, because
  OpenCost re-exports it, and includes finished pods.
- Every kube-state-metrics series is filtered on job="kube-state-metrics" for the same reason.
- "Base workers" = nodes that are neither control plane (kube_node_role) nor Karpenter burst nodes.
  Karpenter names nodes after their NodeClaim, <nodepool>-<suffix>, so burst nodes match burst-.*.
- Projections fit a straight line (predict_linear / deriv) to hourly samples over $lookback and
  extend it by $horizon. They need history: with less data than $lookback they use what exists and
  are noisy. Per-node history also restarts when a node is replaced (new name), so the base-worker
  totals are the steadier signal.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
DS = {"type": "prometheus", "uid": "prometheus"}
KSM = 'job="kube-state-metrics"'

# --- building blocks (per node) ---------------------------------------------------------------------
CPU_REQ = "sum by (node) (cluster:namespace:pod_cpu:active:kube_pod_container_resource_requests)"
MEM_REQ = "sum by (node) (cluster:namespace:pod_memory:active:kube_pod_container_resource_requests)"
CPU_USE = "sum by (node) (node_namespace_pod_container:container_cpu_usage_seconds_total:sum_irate)"
MEM_USE = "sum by (node) (node_namespace_pod_container:container_memory_working_set_bytes)"
CPU_ALLOC = f'sum by (node) (kube_node_status_allocatable{{{KSM},resource="cpu"}})'
MEM_ALLOC = f'sum by (node) (kube_node_status_allocatable{{{KSM},resource="memory"}})'
POD_ALLOC = f'sum by (node) (kube_node_status_allocatable{{{KSM},resource="pods"}})'
PODS = (f'count by (node) (max by (node, namespace, pod) (kube_pod_info{{{KSM},node!=""}})'
        f' and on (namespace, pod) max by (namespace, pod) (kube_pod_status_phase{{{KSM},phase=~"Pending|Running"}} == 1))')

CONTROL_PLANE = f'kube_node_role{{{KSM},role="control-plane"}}'
BURST = 'node=~"burst-.*"'
BURST_NODES = f'kube_node_info{{{KSM},{BURST}}}'


def base_only(expr):
    """Total over base workers: not control plane, not a Karpenter burst node."""
    return f'sum(({expr}) unless on (node) {CONTROL_PLANE} unless on (node) {BURST_NODES})'


def ratio(num, den):
    return f"({num}) / ({den})"


def projected(expr):
    """Value of `expr` $horizon from now, from a linear fit to hourly samples over $lookback."""
    return f"clamp_min(predict_linear(({expr})[$lookback:1h], $horizon), 0)"


def days_to_full(used, cap):
    """Days until `used` reaches `cap` at the slope over $lookback; only when it is growing."""
    return f"(({cap}) - ({used})) / (deriv(({used})[$lookback:1h]) > 0) / 86400"


# Base-worker totals.
W_CPU_REQ, W_CPU_ALLOC = base_only(CPU_REQ), base_only(CPU_ALLOC)
W_MEM_REQ, W_MEM_ALLOC = base_only(MEM_REQ), base_only(MEM_ALLOC)
W_CPU_USE, W_MEM_USE = base_only(CPU_USE), base_only(MEM_USE)
W_PODS, W_POD_ALLOC = base_only(PODS), base_only(POD_ALLOC)

# Days of history behind the fit: age of the oldest hourly sample of the base workers' CPU requests.
HISTORY_DAYS = f"(time() - min_over_time(timestamp({W_CPU_REQ})[$lookback:1h])) / 86400"

# Per node, without burst nodes (they come and go, so a trend per burst node means nothing).
def steady(expr):
    return f'({expr}) unless on (node) {BURST_NODES}'


# --- panel helpers -----------------------------------------------------------------------------------
PCT_STEPS = [{"color": "green", "value": None}, {"color": "orange", "value": 0.7}, {"color": "red", "value": 0.85}]
DAY_STEPS = [{"color": "red", "value": None}, {"color": "orange", "value": 30}, {"color": "green", "value": 90}]


def target(expr, legend="", ref="A", instant=False, fmt="time_series"):
    t = {"datasource": DS, "expr": expr, "legendFormat": legend, "refId": ref, "format": fmt}
    if instant:
        t.update({"instant": True, "range": False})
    return t


def stat(pid, title, expr, x, y, desc, unit="percentunit", steps=PCT_STEPS, w=4, no_value="—", decimals=0):
    return {
        "id": pid, "type": "stat", "title": title, "description": desc, "datasource": DS,
        "gridPos": {"h": 5, "w": w, "x": x, "y": y},
        "targets": [target(expr, instant=True)],
        "fieldConfig": {"defaults": {"unit": unit, "decimals": decimals, "noValue": no_value,
                                     "thresholds": {"mode": "absolute", "steps": steps},
                                     "color": {"mode": "thresholds"}}, "overrides": []},
        "options": {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "background",
                    "graphMode": "none", "textMode": "value"},
    }


def row(pid, title, y):
    return {"id": pid, "type": "row", "title": title, "collapsed": False,
            "gridPos": {"h": 1, "w": 24, "x": 0, "y": y}, "panels": []}


def lines(pid, title, expr, legend, x, y, w, desc, unit="percentunit", h=8, steps=PCT_STEPS, maxv=None):
    defaults = {"unit": unit, "min": 0, "custom": {"fillOpacity": 5, "thresholdsStyle": {"mode": "line+area"}},
                "thresholds": {"mode": "absolute", "steps": steps}, "color": {"mode": "palette-classic"}}
    if maxv is not None:
        defaults["max"] = maxv
    return {
        "id": pid, "type": "timeseries", "title": title, "datasource": DS, "description": desc,
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "targets": [target(expr, legend)],
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": {"legend": {"displayMode": "table", "placement": "bottom", "calcs": ["lastNotNull", "max"]},
                    "tooltip": {"mode": "multi", "sort": "desc"}},
    }


def table(pid, title, cols, y, desc, h=8):
    """cols: list of (ref, header, expr, kind) with kind in pct | days | cores | bytes | count."""
    overrides = []
    for ref, header, _, kind in cols:
        props = []
        if kind == "pct":
            props = [{"id": "unit", "value": "percentunit"}, {"id": "decimals", "value": 0},
                     {"id": "min", "value": 0}, {"id": "max", "value": 1},
                     {"id": "thresholds", "value": {"mode": "absolute", "steps": PCT_STEPS}},
                     {"id": "custom.cellOptions", "value": {"type": "gauge", "mode": "gradient"}}]
        elif kind == "days":
            props = [{"id": "unit", "value": "d"}, {"id": "decimals", "value": 0},
                     {"id": "noValue", "value": "not growing"},
                     {"id": "thresholds", "value": {"mode": "absolute", "steps": DAY_STEPS}},
                     {"id": "custom.cellOptions", "value": {"type": "color-text"}}]
        elif kind == "cores":
            props = [{"id": "unit", "value": "none"}, {"id": "decimals", "value": 2}]
        elif kind == "bytes":
            props = [{"id": "unit", "value": "bytes"}, {"id": "decimals", "value": 1}]
        overrides.append({"matcher": {"id": "byName", "options": header}, "properties": props})
    return {
        "id": pid, "type": "table", "title": title, "datasource": DS, "description": desc,
        "gridPos": {"h": h, "w": 24, "x": 0, "y": y},
        "targets": [target(expr, ref=ref, instant=True, fmt="table") for ref, _, expr, _ in cols],
        "transformations": [
            {"id": "merge", "options": {}},
            {"id": "organize", "options": {"excludeByName": {"Time": True},
                                           "renameByName": {"node": "Node",
                                                            **{f"Value #{r}": hd for r, hd, _, _ in cols}}}},
        ],
        "fieldConfig": {"defaults": {}, "overrides": overrides},
        "options": {"showHeader": True, "sortBy": [{"displayName": "Node", "desc": False}]},
    }


# --- dashboard -----------------------------------------------------------------------------------------
panels = [
    row(100, "Now: base workers (no control plane, no burst nodes)", 0),
    stat(1, "CPU requested", ratio(W_CPU_REQ, W_CPU_ALLOC), 0, 1,
         "Sum of CPU requests of running/pending pods / allocatable CPU. What the scheduler packs by."),
    stat(2, "CPU used", ratio(W_CPU_USE, W_CPU_ALLOC), 4, 1, "Actual CPU use / allocatable CPU."),
    stat(3, "Memory requested", ratio(W_MEM_REQ, W_MEM_ALLOC), 8, 1,
         "Sum of memory requests / allocatable memory."),
    stat(4, "Memory used", ratio(W_MEM_USE, W_MEM_ALLOC), 12, 1,
         "Container working set / allocatable memory."),
    stat(5, "Pods", ratio(W_PODS, W_POD_ALLOC), 16, 1, "Running + pending pods / pod capacity."),
    stat(6, "Burst nodes now", f'count(kube_node_info{{{KSM},{BURST}}})', 20, 1,
         "Karpenter burst nodes running. Often non-zero means the base workers are too small.",
         unit="none", steps=[{"color": "green", "value": None}, {"color": "orange", "value": 1}],
         no_value="0"),

    row(101, "Per node", 6),
    table(10, "Utilization per node", [
        ("CA", "CPU alloc", CPU_ALLOC, "cores"),
        ("CR", "CPU requested", ratio(CPU_REQ, CPU_ALLOC), "pct"),
        ("CU", "CPU used", ratio(CPU_USE, CPU_ALLOC), "pct"),
        ("MA", "Mem alloc", MEM_ALLOC, "bytes"),
        ("MR", "Mem requested", ratio(MEM_REQ, MEM_ALLOC), "pct"),
        ("MU", "Mem used", ratio(MEM_USE, MEM_ALLOC), "pct"),
        ("P", "Pods", ratio(PODS, POD_ALLOC), "pct"),
    ], 7, "Every node, including the control plane and burst nodes. Requested = what the scheduler sees; "
          "used = what pods actually consume.", h=7),

    row(102, "Projection: $horizon ahead, fitted over the last $lookback", 14),
    stat(25, "History in the fit", HISTORY_DAYS, 0, 15,
         "Days of data the projections are fitted to (at most $lookback). Under a few days, the projections "
         "mostly reflect installs and restarts, not growth.",
         unit="d", steps=[{"color": "orange", "value": None}, {"color": "green", "value": 3}], w=4, decimals=1),
    stat(20, "CPU requested in $horizon", ratio(projected(W_CPU_REQ), W_CPU_ALLOC), 4, 15,
         "Base workers' CPU requests, extrapolated linearly, over today's allocatable CPU. Above 100% means "
         "pods won't fit without Karpenter or bigger workers.", w=5),
    stat(21, "Memory requested in $horizon", ratio(projected(W_MEM_REQ), W_MEM_ALLOC), 9, 15,
         "Base workers' memory requests, extrapolated, over today's allocatable memory.", w=5),
    stat(22, "Days until CPU requests are full", days_to_full(W_CPU_REQ, W_CPU_ALLOC), 14, 15,
         "At the growth rate over $lookback. Empty when requests aren't growing.",
         unit="d", steps=DAY_STEPS, w=5, no_value="not growing"),
    stat(23, "Days until memory requests are full", days_to_full(W_MEM_REQ, W_MEM_ALLOC), 19, 15,
         "At the growth rate over $lookback. Empty when requests aren't growing.",
         unit="d", steps=DAY_STEPS, w=5, no_value="not growing"),
    table(24, "Projection per node (burst nodes excluded)", [
        ("CR", "CPU req now", steady(ratio(CPU_REQ, CPU_ALLOC)), "pct"),
        ("CP", "CPU req in $horizon", steady(ratio(projected(CPU_REQ), CPU_ALLOC)), "pct"),
        ("CD", "CPU full in", steady(days_to_full(CPU_REQ, CPU_ALLOC)), "days"),
        ("MR", "Mem req now", steady(ratio(MEM_REQ, MEM_ALLOC)), "pct"),
        ("MP", "Mem req in $horizon", steady(ratio(projected(MEM_REQ), MEM_ALLOC)), "pct"),
        ("MD", "Mem full in", steady(days_to_full(MEM_REQ, MEM_ALLOC)), "days"),
        ("UP", "Mem used in $horizon", steady(ratio(projected(MEM_USE), MEM_ALLOC)), "pct"),
    ], 20, "Linear fit per node. A node's history restarts when it is replaced, so trust the totals above "
           "more than a young node's row.", h=6),

    row(103, "History", 26),
    lines(30, "CPU requested per node", ratio(CPU_REQ, CPU_ALLOC), "{{node}}", 0, 27, 12,
          "CPU requests / allocatable, per node."),
    lines(31, "CPU used per node", ratio(CPU_USE, CPU_ALLOC), "{{node}}", 12, 27, 12,
          "CPU use / allocatable, per node."),
    lines(32, "Memory requested per node", ratio(MEM_REQ, MEM_ALLOC), "{{node}}", 0, 35, 12,
          "Memory requests / allocatable, per node."),
    lines(33, "Memory used per node", ratio(MEM_USE, MEM_ALLOC), "{{node}}", 12, 35, 12,
          "Working set / allocatable, per node."),
    lines(34, "Base workers: requested vs allocatable (cores)", f'{W_CPU_REQ}', "CPU requested", 0, 43, 12,
          "Base workers' total CPU requests; the red line is their allocatable CPU.", unit="none",
          steps=[{"color": "green", "value": None}]),
    lines(35, "Karpenter burst", f'count(kube_node_info{{{KSM},{BURST}}}) or vector(0)', "burst nodes",
          12, 43, 12, "Burst nodes over time, and pods waiting for a node.", unit="none",
          steps=[{"color": "green", "value": None}]),
]

# Panel 34: add allocatable as a second series; panel 35: pending pods.
panels[-2]["targets"].append(target(W_CPU_ALLOC, "CPU allocatable", ref="B"))
panels[-2]["fieldConfig"]["overrides"] = [{"matcher": {"id": "byName", "options": "CPU allocatable"},
                                           "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": "red"}},
                                                          {"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [10, 10]}}]}]
panels[-1]["targets"].append(target(f'sum(kube_pod_status_phase{{{KSM},phase="Pending"}}) or vector(0)',
                                    "pending pods", ref="B"))


# --- Karpenter (its own metrics, scraped by components/karpenter/base/podmonitor.yaml) ------------------------------
# Counters reset when the controller restarts; increase() handles that.
KJ = 'job="kube-system/karpenter"'
POOL_CPU = f'sum(karpenter_nodepools_usage{{{KJ},nodepool="burst",resource_type="cpu"}})'
POOL_CPU_LIMIT = f'sum(karpenter_nodepools_limit{{{KJ},nodepool="burst",resource_type="cpu"}})'
POOL_MEM = f'sum(karpenter_nodepools_usage{{{KJ},nodepool="burst",resource_type="memory"}})'
POOL_MEM_LIMIT = f'sum(karpenter_nodepools_limit{{{KJ},nodepool="burst",resource_type="memory"}})'
CLAIMS = f"sum(increase(karpenter_nodeclaims_created_total{{{KJ}}}[$lookback]))"
NODES = f"sum(increase(karpenter_nodes_created_total{{{KJ}}}[$lookback]))"
# NodeClaimNotFoundError on Delete/Get only means the VM was already gone: not a Proxmox problem.
API_ERRORS = f'sum(increase(karpenter_cloudprovider_errors_total{{{KJ},error!="NodeClaimNotFoundError"}}[$lookback]))'


def ts(pid, title, targets, x, y, w, desc, unit="none", h=8, bars=False, overrides=None):
    custom = {"fillOpacity": 60 if bars else 10, "drawStyle": "bars" if bars else "line",
              "stacking": {"mode": "none"}, "showPoints": "never"}
    return {
        "id": pid, "type": "timeseries", "title": title, "datasource": DS, "description": desc,
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "targets": targets,
        "fieldConfig": {"defaults": {"unit": unit, "min": 0, "custom": custom,
                                     "color": {"mode": "palette-classic"}},
                        "overrides": overrides or []},
        "options": {"legend": {"displayMode": "table", "placement": "bottom", "calcs": ["lastNotNull", "max"]},
                    "tooltip": {"mode": "multi", "sort": "desc"}},
    }


DASHED_RED = [{"id": "color", "value": {"mode": "fixed", "fixedColor": "red"}},
              {"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [10, 10]}}]
COUNT_STEPS = [{"color": "green", "value": None}, {"color": "orange", "value": 1}]

panels += [
    row(104, "Karpenter: burst NodePool (Karpenter's own metrics)", 51),
    stat(40, "Burst CPU in use", ratio(POOL_CPU, POOL_CPU_LIMIT), 0, 52,
         "vCPU of the burst nodes Karpenter has provisioned / the NodePool's CPU limit (16). At 100%, "
         "Karpenter can't add nodes and pending pods stay pending.", w=5),
    stat(41, "Burst memory in use", ratio(POOL_MEM, POOL_MEM_LIMIT), 5, 52,
         "Memory of the provisioned burst nodes / the NodePool's memory limit (64 GiB).", w=5),
    stat(42, "Launches that never became nodes ($lookback)", f"clamp_min({CLAIMS} - {NODES}, 0)", 10, 52,
         "NodeClaims created minus nodes registered over $lookback. Each is a VM Karpenter launched but "
         "removed (or is still starting) before it joined: the 'spare NodeClaim' issue in components/karpenter/README.md. "
         "A node that is still booting counts here for a minute or two.",
         unit="none", steps=COUNT_STEPS, w=5, no_value="0"),
    stat(43, "Proxmox API errors ($lookback)", f"{API_ERRORS} or vector(0)", 15, 52,
         "Failed Proxmox API calls, not counting 'NodeClaim not found' (the VM was already gone). "
         "Breakdown in the graph below.",
         unit="none", steps=[{"color": "green", "value": None}, {"color": "red", "value": 1}], w=5),
    stat(44, "Pods Karpenter can't place", f'max(karpenter_scheduler_unschedulable_pods_count{{{KJ}}}) or vector(0)',
         20, 52, "Pods Karpenter found no way to schedule, even with a new node: they don't fit any instance "
         "type, or the NodePool's limits are reached.",
         unit="none", steps=[{"color": "green", "value": None}, {"color": "red", "value": 1}], w=4),
    ts(45, "Burst pool: provisioned vs limit (vCPU)", [
        target(POOL_CPU, "provisioned vCPU"),
        target(POOL_CPU_LIMIT, "limit", ref="B"),
    ], 0, 57, 12, "vCPU of the burst nodes over time; the dashed red line is the NodePool's limit.",
        overrides=[{"matcher": {"id": "byName", "options": "limit"}, "properties": DASHED_RED}]),
    ts(46, "Burst node lifecycle (per hour)", [
        target(f"sum(increase(karpenter_nodeclaims_created_total{{{KJ}}}[1h]))", "NodeClaims created"),
        target(f"sum(increase(karpenter_nodes_created_total{{{KJ}}}[1h]))", "nodes registered", ref="B"),
        target(f"sum by (reason) (increase(karpenter_nodeclaims_disrupted_total{{{KJ}}}[1h]))", "removed: {{reason}}",
               ref="C"),
    ], 12, 57, 12, "Per hour: NodeClaims Karpenter created, nodes that actually registered, and NodeClaims "
                   "removed by reason (empty, underutilized, drifted, expired). More created than registered = "
                   "VMs launched that never joined.", bars=True),
    ts(47, "Pods waiting for a node", [
        target(f"max(karpenter_scheduler_queue_depth{{{KJ},controller=\"provisioner\"}}) or vector(0)",
               "waiting for Karpenter"),
        target(f'max(karpenter_scheduler_unschedulable_pods_count{{{KJ}}}) or vector(0)', "can't be placed", ref="B"),
    ], 0, 65, 12, "Pods queued for Karpenter's provisioner, and pods it can't place on any new node."),
    ts(48, "Time from pod creation to bound (p99 / p90, 1h)", [
        target(f"histogram_quantile(0.99, sum by (le) (rate(karpenter_pods_bound_duration_seconds_bucket{{{KJ}}}[1h])))",
               "p99"),
        target(f"histogram_quantile(0.90, sum by (le) (rate(karpenter_pods_bound_duration_seconds_bucket{{{KJ}}}[1h])))",
               "p90", ref="B"),
    ], 12, 65, 12, "Every pod in the cluster, as Karpenter sees them. Most bind in milliseconds; pods that "
                   "waited for a new burst node show up in the tail (about 100-140 s each).", unit="s"),
    ts(49, "Proxmox API calls and errors (per hour)", [
        target(f"sum by (method) (increase(karpenter_cloudprovider_duration_seconds_count{{{KJ}}}[1h]))",
               "calls: {{method}}"),
        target(f"sum by (method, error) (increase(karpenter_cloudprovider_errors_total{{{KJ}}}[1h]))",
               "error: {{method}} {{error}}", ref="B"),
    ], 0, 73, 24, "Calls from Karpenter's Proxmox provider by method, and errors by method and type. "
                  "NodeClaimNotFoundError means the VM was already gone and is harmless.", h=7, bars=True),
]


def custom_var(name, label, options, default):
    """options: list of (text, value)."""
    opts = [{"text": t, "value": v, "selected": t == default} for t, v in options]
    cur = next(o for o in opts if o["selected"])
    return {"name": name, "label": label, "type": "custom", "hide": 0,
            "query": ",".join(f"{t} : {v}" for t, v in options),
            "options": opts, "current": {"text": cur["text"], "value": cur["value"], "selected": True}}


dashboard = {
    "uid": "capacity-olympians", "title": "Capacity / Nodes (olympians)",
    "description": "How full each node is (requests and usage) and where requests are heading.",
    "tags": ["capacity", "nodes"], "timezone": "browser", "schemaVersion": 39, "version": 1,
    "editable": False, "refresh": "5m", "time": {"from": "now-7d", "to": "now"},
    "templating": {"list": [
        custom_var("lookback", "Fit over", [("1d", "1d"), ("3d", "3d"), ("7d", "7d"), ("14d", "14d"), ("30d", "30d")], "7d"),
        custom_var("horizon", "Project", [("7d", "604800"), ("30d", "2592000"), ("90d", "7776000"), ("180d", "15552000")], "30d"),
    ]},
    "panels": panels,
}


def write(path, name, key, dash):
    body = json.dumps(dash, indent=2)
    with open(path, "w") as f:
        f.write("# GENERATED by monitoring/hack/gen-capacity-dashboard.py; edit that script, not this file.\n")
        f.write("# Picked up by the kube-prometheus-stack Grafana sidecar (label grafana_dashboard=1, any namespace).\n")
        f.write(f"apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: {name}\n  namespace: monitoring\n")
        f.write(f"  labels:\n    grafana_dashboard: \"1\"\ndata:\n  {key}: |\n")
        for line in body.splitlines():
            f.write("    " + line + "\n")
    print("wrote", os.path.relpath(path))


if __name__ == "__main__":
    write(os.path.join(HERE, "..", "base", "grafana-dashboard-capacity.yaml"),
          "capacity-grafana-dashboard", "capacity-nodes.json", dashboard)
