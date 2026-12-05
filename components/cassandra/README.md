# cassandra: the Mac Mini's Ollama, by a stable in-cluster name

Gives pods a stable name for the Ollama server on **Cassandra**, a Mac Mini M4 Pro outside the
cluster at `192.168.1.17`. In-cluster clients use **`http://cassandra.ollama.svc:11434`**.

Deployed by Argo CD (`apps/cassandra.yaml`, automated sync, prune and self-heal). Ported from
kube-source `cassandra/` (muses cluster) on 2026-12-05.

## What it creates

| Object | Purpose |
| --- | --- |
| Namespace `ollama` | `cost-center: platform`, Pod Security `restricted`. Created here, because olympians has no in-cluster Ollama component. |
| Service `cassandra` | ClusterIP on 11434, in front of the proxy pods |
| Deployment `cassandra-proxy` | Two `socat` pods that forward TCP to `192.168.1.17:11434` |
| Job `cassandra-models-job` | PostSync hook: asks the Mac Mini to pull the models in its `MODELS` list |

The models are `ministral-3:3b`, `nemotron-3-nano:latest`, `gpt-oss:latest` and `nomic-embed-text:latest`.

## Why a proxy, not an EndpointSlice
kube-source used a selector-less headless Service with a hand-written EndpointSlice. Argo CD on
olympians excludes `Endpoints` and `EndpointSlice` (`argocd-cm` `resource.exclusions`, from
kube-olympians), so it would never apply one, and there is no unicast DNS name for the Mac Mini to
use with an ExternalName Service. `socat` does the same job from git, at the cost of one hop.
Responses stream through it unchanged.

## Requirements
- Ollama on the Mac Mini listening on its network interface (`OLLAMA_HOST=0.0.0.0`), not only
  on localhost.
- The Mac Mini keeping `192.168.1.17`. If it changes, edit `base/proxy.yaml` and commit.

## Notes
- **The models Job runs after every sync** of this Application: any commit to this component, or
  self-heal. Pulling a model that's already there is quick. To pull again without a change,
  sync the Application in Argo CD. To change the list, edit `MODELS` in `base/pull-models-job.yaml`.
- **The last Job run stays** (with its logs) until the next sync replaces it:
  `kubectl -n ollama logs job/cassandra-models-job`.
- **The proxy pods stay Ready when the Mac Mini is off or asleep.** Their probes check only that
  socat is listening; clients get a connection reset instead.
- **Check the path end to end:**
  `kubectl -n ollama run t --rm -it --restart=Never --image=curlimages/curl:8.23.0 -- curl -s http://cassandra:11434/api/version`
