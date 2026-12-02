#!/usr/bin/env python3
"""Generate the Argo CD Grafana dashboard as a ConfigMap (picked up by the kube-prometheus-stack
Grafana sidecar, label grafana_dashboard=1, any namespace):

  base/grafana-dashboard.yaml   Argo CD (olympians)

Re-run after editing, then commit; Argo CD applies it:
  python3 components/argocd-monitoring/hack/gen-dashboard.py

Data comes from the argocd PodMonitor (base/podmonitor.yaml): job = the pod's
app.kubernetes.io/name (argocd-application-controller, argocd-server, argocd-repo-server,
argocd-applicationset-controller), namespace = argocd.

Notes on the queries:
- argocd_app_info is a gauge, 1 per Application, carrying sync_status, health_status and the
  source/destination as labels. The metric's own "namespace" label (the Application's namespace)
  clashes with the target's, so Prometheus keeps it as exported_namespace.
- Counters reset when a component restarts; increase() handles that, but the first event after a
  restart can go uncounted.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
DS = {"type": "prometheus", "uid": "prometheus"}
NS = 'namespace="argocd"'

panels = []


def target(expr, legend="", ref="A", fmt="time_series", instant=False):
    t = {"datasource": DS, "expr": expr, "legendFormat": legend, "refId": ref, "format": fmt}
    if instant:
        t["instant"] = True
        t["range"] = False
    return t


def row(pid, title, y):
    panels.append({"id": pid, "type": "row", "title": title, "collapsed": False,
                   "gridPos": {"h": 1, "w": 24, "x": 0, "y": y}, "panels": []})


def stat(pid, title, expr, x, y, desc, steps, w=4, unit="none", no_value="0", text=False, legend=""):
    panels.append({
        "id": pid, "type": "stat", "title": title, "description": desc, "datasource": DS,
        "gridPos": {"h": 4, "w": w, "x": x, "y": y},
        "targets": [target(expr, legend, instant=True)],
        "fieldConfig": {"defaults": {"unit": unit, "noValue": no_value,
                                     "thresholds": {"mode": "absolute", "steps": steps}},
                        "overrides": []},
        "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "/^version$/" if text else "",
                                      "values": False},
                    "colorMode": "background", "graphMode": "none", "textMode": "value",
                    "justifyMode": "center"},
    })


def ts(pid, title, targets, x, y, desc, w=12, h=8, unit="short", stack=False, bars=False, legend_calcs=("mean", "max")):
    panels.append({
        "id": pid, "type": "timeseries", "title": title, "datasource": DS, "description": desc,
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "targets": targets,
        "fieldConfig": {"defaults": {
            "unit": unit,
            "custom": {"drawStyle": "bars" if bars else "line", "lineWidth": 1,
                       "fillOpacity": 60 if bars else 10, "showPoints": "never",
                       "stacking": {"mode": "normal" if stack else "none", "group": "A"}},
        }, "overrides": []},
        "options": {"legend": {"displayMode": "table", "placement": "right", "calcs": list(legend_calcs)},
                    "tooltip": {"mode": "multi", "sort": "desc"}},
    })


GREEN = [{"color": "green", "value": None}]
BAD_IF_ANY = [{"color": "green", "value": None}, {"color": "red", "value": 1}]
WARN_IF_ANY = [{"color": "green", "value": None}, {"color": "orange", "value": 1}]

# --- Overview ----------------------------------------------------------------------------------
row(100, "Overview", 0)
stat(1, "Applications", "count(argocd_app_info)", 0, 1,
     "Applications the controller knows about, root included.", [{"color": "blue", "value": None}])
stat(2, "Out of sync", 'count(argocd_app_info{sync_status!="Synced"}) or vector(0)', 4, 1,
     "Applications not Synced (OutOfSync or Unknown). With automated sync this should be 0 except for a few minutes after a commit.",
     WARN_IF_ANY)
stat(3, "Not healthy", 'count(argocd_app_info{health_status!="Healthy"}) or vector(0)', 8, 1,
     "Applications whose health isn't Healthy (Progressing, Degraded, Missing, Suspended, Unknown).",
     WARN_IF_ANY)
stat(4, "Failed syncs (24h)", 'sum(increase(argocd_app_sync_total{phase=~"Error|Failed"}[24h])) or vector(0)', 12, 1,
     "Sync operations that ended Error or Failed in the last 24 hours.", BAD_IF_ANY)
stat(5, "Components down", f'count(up{{{NS}, job=~"argocd-.*"}} == 0) or vector(0)', 16, 1,
     "Argo CD pods Prometheus can't scrape (controller, server, repo-server, ApplicationSet controller).",
     BAD_IF_ANY)
stat(6, "Version", "max by (version) (argocd_info)", 20, 1,
     "Argo CD version, from argocd_info.", [{"color": "blue", "value": None}], text=True, no_value="—")

# Application table: one row per app, sync and health colored.
panels.append({
    "id": 7, "type": "table", "title": "Applications",
    "description": "Every Application with its sync and health status, source and destination.",
    "datasource": DS, "gridPos": {"h": 9, "w": 24, "x": 0, "y": 5},
    "targets": [target("max by (name, sync_status, health_status, dest_namespace, repo) (argocd_app_info)",
                       fmt="table", instant=True)],
    "transformations": [{"id": "organize", "options": {
        "excludeByName": {"Time": True, "Value": True},
        "indexByName": {"name": 0, "sync_status": 1, "health_status": 2, "dest_namespace": 3, "repo": 4},
        "renameByName": {"name": "Application", "sync_status": "Sync", "health_status": "Health",
                         "dest_namespace": "Namespace", "repo": "Source"}}}],
    "fieldConfig": {"defaults": {"custom": {"align": "left"}}, "overrides": [
        {"matcher": {"id": "byName", "options": "Sync"}, "properties": [
            {"id": "custom.cellOptions", "value": {"type": "color-background"}},
            {"id": "mappings", "value": [{"type": "value", "options": {
                "Synced": {"color": "green", "index": 0},
                "OutOfSync": {"color": "orange", "index": 1},
                "Unknown": {"color": "red", "index": 2}}}]}]},
        {"matcher": {"id": "byName", "options": "Health"}, "properties": [
            {"id": "custom.cellOptions", "value": {"type": "color-background"}},
            {"id": "mappings", "value": [{"type": "value", "options": {
                "Healthy": {"color": "green", "index": 0},
                "Progressing": {"color": "blue", "index": 1},
                "Suspended": {"color": "purple", "index": 2},
                "Degraded": {"color": "red", "index": 3},
                "Missing": {"color": "red", "index": 4},
                "Unknown": {"color": "orange", "index": 5}}}]}]},
    ]},
    "options": {"showHeader": True, "sortBy": [{"displayName": "Application", "desc": False}]},
})

# --- Syncs -------------------------------------------------------------------------------------
row(101, "Syncs", 14)
ts(10, "Syncs per hour by application", [
    target("sum by (name) (increase(argocd_app_sync_total[1h]))", "{{name}}")], 0, 15,
    "Sync operations started per hour (any result). A steady stream for one app means it keeps drifting and self-heal keeps re-applying it.",
    bars=True, stack=True, legend_calcs=("sum",))
ts(11, "Sync results per hour", [
    target("sum by (phase) (increase(argocd_app_sync_total[1h]))", "{{phase}}")], 12, 15,
    "Sync operations per hour by result: Succeeded, Failed (the sync ran and something was rejected) or Error (it couldn't run).",
    bars=True, stack=True, legend_calcs=("sum",))
ts(12, "Applications by status", [
    target('count by (sync_status) (argocd_app_info)', "sync: {{sync_status}}", "A"),
    target('count by (health_status) (argocd_app_info)', "health: {{health_status}}", "B")], 0, 23,
    "How many Applications are in each sync and health state over time.", legend_calcs=("lastNotNull",))
ts(13, "Average sync duration", [
    target("sum by (name) (increase(argocd_app_sync_duration_seconds_total[1h])) / sum by (name) (increase(argocd_app_sync_total[1h]))",
           "{{name}}")], 12, 23,
    "Seconds per sync, averaged over the hour, per application. Large charts (monitoring) and syncs with hooks take longest.",
    unit="s")

# --- Application controller --------------------------------------------------------------------
row(102, "Application controller", 31)
ts(20, "Reconcile duration", [
    target("histogram_quantile(0.5, sum by (le) (rate(argocd_app_reconcile_bucket[5m])))", "p50", "A"),
    target("histogram_quantile(0.95, sum by (le) (rate(argocd_app_reconcile_bucket[5m])))", "p95", "B")], 0, 32,
    "How long one reconcile (comparing an app's desired and live state) takes.", w=8, unit="s")
ts(21, "Reconciles per minute", [
    target("sum(rate(argocd_app_reconcile_count[5m])) * 60", "reconciles")], 8, 32,
    "Reconciles per minute, all applications (the metric has no per-app label). Apps are refreshed every 3 minutes and on every watched change.",
    w=8)
ts(22, "Work queues", [
    target(f'sum by (name) (workqueue_depth{{{NS}, job="argocd-application-controller"}})', "{{name}}")], 16, 32,
    "Items waiting in the controller's queues. Staying above 0 means the controller can't keep up.", w=8)
ts(23, "Kubernetes API requests", [
    target('sum by (verb, response_code) (rate(argocd_app_k8s_request_total[5m]))', "{{verb}} {{response_code}}")], 0, 40,
    "Requests the controller makes to the API server while syncing and refreshing, by verb and response code.",
    w=8, unit="reqps")
ts(24, "Cluster cache: objects watched", [
    target("sum(argocd_cluster_api_resource_objects)", "objects", "A"),
    target("sum(argocd_cluster_api_resources)", "resource types", "B")], 8, 40,
    "Objects and resource types the controller keeps in its cluster cache.", w=8)
ts(25, "Cluster events processed", [
    target("sum(rate(argocd_cluster_events_total[5m]))", "events/s")], 16, 40,
    "Watch events from the cluster cache. Spikes follow rollouts and Karpenter scaling.", w=8, unit="ops")

# --- Repo server, git and Redis ----------------------------------------------------------------
row(103, "Repo server, git and Redis", 48)
ts(30, "Git requests", [
    target("sum by (request_type) (rate(argocd_git_request_total[5m])) * 60", "{{request_type}}")], 0, 49,
    "Git operations per minute against Forgejo (fetch, ls-remote). The series only exist after the repo-server's first request of each kind since it started.", w=8)
ts(31, "Git request duration (p95)", [
    target("histogram_quantile(0.95, sum by (le, request_type) (rate(argocd_git_request_duration_seconds_bucket[5m])))",
           "{{request_type}}")], 8, 49,
    "95th percentile git request time. Slow here means Forgejo or the network is slow.", w=8, unit="s")
ts(32, "gRPC errors", [
    target(f'(sum by (job, grpc_method, grpc_code) (rate(grpc_server_handled_total{{{NS}, grpc_code!="OK"}}[5m])) > 0)',
           "{{job}} {{grpc_method}} {{grpc_code}}")], 16, 49,
    "Failed gRPC calls on the server and repo-server, e.g. manifest generation errors (a broken chart or kustomization). Only non-zero series; empty is good.",
    w=8, unit="reqps")
ts(33, "Redis requests", [
    target('sum by (initiator, failed) (rate(argocd_redis_request_total[5m]))', "{{initiator}} failed={{failed}}")], 0, 57,
    "Cache requests to Argo CD's Redis by component. failed=true means Redis errors.", w=12, unit="reqps")
ts(34, "Kubectl requests by component", [
    target(f'sum by (job) (rate(argocd_kubectl_requests_total{{{NS}}}[5m]))', "{{job}}")], 12, 57,
    "Kubernetes client requests per component.", w=12, unit="reqps")

# --- Resources ---------------------------------------------------------------------------------
row(104, "Resources", 65)
ts(40, "CPU by pod", [
    target(f'sum by (pod) (rate(container_cpu_usage_seconds_total{{{NS}, container!=""}}[5m]))', "{{pod}}")], 0, 66,
    "CPU used by each Argo CD pod (cAdvisor).", unit="cores")
ts(41, "Memory by pod", [
    target(f'sum by (pod) (container_memory_working_set_bytes{{{NS}, container!=""}})', "{{pod}}")], 12, 66,
    "Working-set memory per pod. The repo-server spikes while rendering charts (1Gi limit).", unit="bytes")

dashboard = {
    "uid": "argocd-olympians", "title": "Argo CD (olympians)",
    "description": "Argo CD's applications, syncs, controller, repo-server and resources.",
    "tags": ["argocd", "gitops"], "timezone": "browser", "schemaVersion": 39, "version": 1,
    "editable": False, "refresh": "1m", "time": {"from": "now-24h", "to": "now"},
    "links": [{"title": "Argo CD", "type": "link", "url": "https://argocd.faultycloud.xyz", "targetBlank": True}],
    "templating": {"list": []},
    "panels": panels,
}


def write(path, name, key, dash):
    body = json.dumps(dash, indent=2)
    with open(path, "w") as f:
        f.write("# GENERATED by hack/gen-dashboard.py; edit that script, not this file.\n")
        f.write("# Picked up by the kube-prometheus-stack Grafana sidecar (label grafana_dashboard=1, any namespace).\n")
        f.write(f"apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: {name}\n  namespace: argocd\n")
        f.write(f"  labels:\n    grafana_dashboard: \"1\"\ndata:\n  {key}: |\n")
        for line in body.splitlines():
            f.write("    " + line + "\n")
    print("wrote", os.path.relpath(path))


if __name__ == "__main__":
    write(os.path.join(HERE, "..", "base", "grafana-dashboard.yaml"),
          "argocd-grafana-dashboard", "argocd.json", dashboard)
