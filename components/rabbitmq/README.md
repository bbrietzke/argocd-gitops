# RabbitMQ: operators and one cluster

Two operators run in `rabbitmq-system`, both installed from their pinned upstream release manifests:
- the [RabbitMQ Cluster Operator](https://github.com/rabbitmq/cluster-operator) (**v2.23.3**,
  `operator/kustomization.yaml`), which manages `RabbitmqCluster` resources
- the [Messaging Topology Operator](https://github.com/rabbitmq/messaging-topology-operator)
  (**v1.20.6**, `topology-operator/kustomization.yaml`), which manages what's inside a cluster: vhosts,
  users, permissions, queues, exchanges, bindings, policies and so on

One cluster, **`rabbitmq`** in namespace `rabbitmq`, is hosted for the cluster's apps.

Deployed by **Argo CD** (`apps/rabbitmq.yaml`) from three sources:
- `operator/`: the cluster operator plus a PodMonitor
- `topology-operator/`: the topology operator plus a ServiceMonitor
- `cluster/`: the namespace, the admin login's ExternalSecret, the RabbitmqCluster (sync wave 1), a
  ServiceMonitor, Grafana dashboards
  and the LAN route

## Using it

| What | Where |
| --- | --- |
| AMQP | `rabbitmq.rabbitmq.svc:5672` (in-cluster only) |
| Management UI | **https://rabbitmq.faultycloud.xyz** (LAN only), or `kubectl -n rabbitmq port-forward svc/rabbitmq 15672` |
| Admin login | Bitwarden `rabbitmq/rabbitmq-admin/username` (`admin`) and `rabbitmq/rabbitmq-admin/password`, synced to Secret `rabbitmq/rabbitmq-admin` (`username`, `password`, also `host`, `port`, `connection_string`): `kubectl -n rabbitmq get secret rabbitmq-admin -o jsonpath='{.data.password}' \| base64 -d` |
| Dashboards | Grafana: RabbitMQ-Overview, RabbitMQ-Quorum-Queues-Raft, RabbitMQ-Stream, Erlang-Distribution, Erlang-Memory-Allocators. Pick namespace `rabbitmq`, cluster `rabbitmq` |
| Prometheus metrics | `:15692`, scraped by `cluster/servicemonitor.yaml` (aggregated plus per-queue) |

### Giving an app its own vhost and user
Don't hand apps the default admin login. Declare a vhost, a user and its permissions in the app's own
component, next to the app. The topology operator creates them in RabbitMQ:

```yaml
apiVersion: rabbitmq.com/v1beta1
kind: Vhost
metadata: {name: myapp, namespace: myapp}
spec:
  name: myapp
  rabbitmqClusterReference: {name: rabbitmq, namespace: rabbitmq}
---
apiVersion: rabbitmq.com/v1beta1
kind: User
metadata: {name: myapp, namespace: myapp}
spec:
  rabbitmqClusterReference: {name: rabbitmq, namespace: rabbitmq}
  # No importCredentialsSecret: the operator generates a password into Secret "myapp-user-credentials".
---
apiVersion: rabbitmq.com/v1beta1
kind: Permission
metadata: {name: myapp, namespace: myapp}
spec:
  vhost: myapp
  userReference: {name: myapp}
  permissions: {configure: ".*", write: ".*", read: ".*"}
  rabbitmqClusterReference: {name: rabbitmq, namespace: rabbitmq}
```

- The app reads `username` and `password` from Secret `<user>-user-credentials` in its own namespace.
- **Any namespace may do this.** The RabbitmqCluster carries
  `rabbitmq.com/topology-allowed-namespaces: "*"`, and everything arrives through Argo CD.
- To bring your own password (for example from Bitwarden through an ExternalSecret), set
  `importCredentialsSecret` on the User. The Secret needs `username` and `password` keys.
- Queues, exchanges, bindings and policies work the same way. List them with
  `kubectl get queues,exchanges,bindings,policies -A`.
- **Deleting one of these objects deletes it in RabbitMQ**, and a deleted Queue loses its messages.
  Set `deletionPolicy: retain` on a Queue or Vhost to keep it.

## Changing the admin password
RabbitMQ reads the login from `default_user.conf` **only when it first creates its data directory**
(the 10Gi PVC). After that, the password lives in RabbitMQ's own database, and changing it in
Bitwarden alone does nothing to RabbitMQ. It does change the Secret, though, and the topology
operator then logs in with a password RabbitMQ doesn't know. So change both, in this order:
1. `kubectl -n rabbitmq exec rabbitmq-server-0 -c rabbitmq -- rabbitmqctl change_password admin '<new password>'`
2. Put the same password in Bitwarden (`rabbitmq/rabbitmq-admin/password`).
3. Force the sync: `kubectl -n rabbitmq annotate externalsecret rabbitmq-admin force-sync=$(date +%s) --overwrite`

Use letters and digits only: the password also goes into `default_user.conf` and the AMQP URL in
`connection_string`, unescaped.

**After a cluster rebuild** the PVC is new, so RabbitMQ starts with the login from Bitwarden.

The login was created on 2026-12-05: a random 32-character password, written to Bitwarden with a
one-off PushSecret (`updatePolicy: IfNotExists`) from a temporary Secret in `kube-system`. A
temporary ExternalSecret read it back and the sha256 matched. Then all three were deleted.

## Tasks

| Task | How |
| --- | --- |
| Change size, storage, config | Edit `cluster/rabbitmqcluster.yaml` and commit. The operator rolls the StatefulSet. `spec.rabbitmq.additionalConfig` takes `rabbitmq.conf` lines |
| Grow the volume | Raise `persistence.storage` (ceph-rbd-ssd allows expansion). It can't shrink |
| More nodes | Raise `replicas` to 3. **It can't go back down**: the operator refuses scale-down |
| Upgrade an operator | Change the release URL version in `operator/` or `topology-operator/kustomization.yaml` and commit. Read the release notes |
| Upgrade RabbitMQ | Change `image` in `cluster/rabbitmqcluster.yaml`. Go one minor version at a time, and enable all stable feature flags first (`rabbitmqctl enable_feature_flag all`). Then re-run `python3 components/rabbitmq/hack/gen-dashboards.py` so the dashboards match the new version, and commit both |
| Take the UI off the LAN | Remove `route.yaml` from `cluster/kustomization.yaml` |
| Remove | Top-level README, "Removing a component". Delete the topology objects (Vhosts, Users, ...) first, while the topology operator still runs: their finalizers otherwise block deletion. Deleting the RabbitmqCluster leaves the PVC (`persistence-rabbitmq-server-0`) behind; delete it by hand to drop the data |

## Design

| Part | Choice |
| --- | --- |
| Operator installs | The upstream release manifests, fetched by kustomize from GitHub at the pinned versions. There's no official Helm chart (Bitnami's is no longer maintained). `operator/` patches the namespace with `cost-center: platform` and Pod Security `restricted`. The topology manifest also defines `rabbitmq-system`, which `topology-operator/` deletes, so the Application renders the namespace only once |
| Webhooks | Both operators get their admission webhook certificates from cert-manager, each from its own self-signed Issuer in `rabbitmq-system`. The webhooks only match `rabbitmq.com` resources |
| Ordering | The RabbitmqCluster is sync wave 1, so it's created once both operators and their webhooks are healthy. It has `SkipDryRunOnMissingResource` because its CRD doesn't exist on the first sync. The HTTPRoute is wave 2: its Service only exists once the operator has built the cluster, and a route to a missing Service is Degraded, which would fail the sync before wave 1 |
| Admin login | `spec.secretBackend.externalSecret: rabbitmq-admin`, so the operator doesn't generate `rabbitmq-default-user`. The ExternalSecret renders the operator's own default-user format (`default_user.conf` for RabbitMQ, `username`/`password` for the topology operator, which follows `status.binding` to this Secret). It's sync wave 0, with the namespace: a new namespace doesn't exist yet at wave -1. RabbitMQ's pods wait for the Secret in any case |
| Replicas | **1**. Fine for a homelab and for classic or quorum queues, but no availability during restarts. 3 is the minimum for quorum queues to survive a node |
| Image | `rabbitmq:4.3.4-management`, pinned (the operator's own default), so an operator upgrade doesn't silently upgrade RabbitMQ |
| Resources | 200m CPU, 1Gi memory (request = limit). The operator default is 2 CPU / 2Gi. RabbitMQ derives its memory high watermark from the limit |
| Storage | 10Gi `ceph-rbd-ssd` |
| Exposure | AMQP: ClusterIP only. Management UI: HTTPRoute `rabbitmq-management` on `traefik-gateway` (LAN, TLS at the Gateway with the wildcard certificate), so the namespace is labeled `olympians/traefik-gateway: allowed`. RabbitMQ's own login protects the UI. Not on `traefik-public` |
| Pod Security | Both namespaces `restricted`. Both operator pods meet it, and so do the RabbitMQ pods the cluster operator builds (non-root, seccomp RuntimeDefault, all capabilities dropped) |
| Metrics | Cluster operator: PodMonitor (HTTP :8080). RabbitMQ: ServiceMonitor (`/metrics` and per-queue `/metrics/detailed`). Topology operator: HTTPS :8443, which only answers callers allowed `GET /metrics`. Its ServiceMonitor is in `monitoring`, using Prometheus's token Secret `kube-prometheus-stack-prometheus-token` like the chart's own monitors (a monitor can only read Secrets from its own namespace), and skips verifying the self-signed certificate |
| Dashboards | `cluster/grafana-dashboards.yaml`, **generated** by `hack/gen-dashboards.py`: RabbitMQ's official dashboards from rabbitmq-server at the tag matching the running image, one ConfigMap each, labeled `grafana_dashboard: "1"`. Edit the script, not the file |

## Not done yet
- **Alert rules.** The cluster operator's `observability/prometheus/rules` has PrometheusRules
  (no majority of nodes ready, disk watermark predicted, file descriptors, unroutable messages, ...),
  ready to adapt.
- **Backups.** The definitions (`rabbitmqctl export_definitions`) are worth keeping; message data
  usually isn't. Topology objects in git cover most of the definitions.
