# Sisyphus cluster bootstrap

This document records the current one-node bootstrap and its intentional
boundaries. It is a recovery and handoff document, not a replacement for
version-pinned vendor documentation.

## Current state

Sisyphus currently runs as one schedulable control-plane node at Netcup. It is
not highly available: a node, disk, provider, or network failure takes the
cluster offline. Talos is the host operating system, Kubernetes is the
orchestrator, and Cilium is the active CNI. Flux has been bootstrapped and is
the in-cluster source of truth.

## Talos installation

The node was booted through the Netcup VNC/console using a Talos Image Factory
image. The image schematic includes these system extensions:

- `siderolabs/iscsi-tools` — required by Longhorn for `iscsid`/`iscsiadm`.
- `siderolabs/util-linux-tools` — provides utilities used by Longhorn, such as
  filesystem trimming support.

The installer image in the machine configuration must use the same schematic as
the boot image. Generated machine configuration and `talosconfig` contain
cluster credentials and must never be committed.

## Netcup networking

The initial maintenance-mode boot had link connectivity but no usable IPv4
address or route. The VNC network screen was used to configure the Netcup
static IPv4 address, gateway, and DNS resolvers. The exact prefix and gateway
must always be taken from Netcup SCP; they must not be guessed.

The final machine configuration must retain this network configuration so a
reboot does not return the node to maintenance mode without networking. Public
management ports should be restricted by the provider/host firewall to the
administrator's source address. Keep Talos TCP 50000 and Kubernetes TCP 6443
reachable only from that restricted address until private management is
available. Do not expose public origin ports: Cloudflare Tunnel does not
require inbound HTTP or HTTPS on the node.

## Kubernetes bootstrap

The machine configuration makes the sole control-plane node schedulable and
sets the CNI to `none` so Talos does not install Flannel. Kube-proxy remains
enabled for the first Cilium deployment. The sequence is:

1. Apply the final Talos machine configuration with `talosctl`.
2. Bootstrap the single etcd member exactly once.
3. Retrieve the kubeconfig.
4. Install Cilium once manually so the node can become Ready.
5. Bootstrap Flux once from a trusted workstation (completed).
6. Let the `cilium` Flux Kustomization adopt and manage the existing Helm
   release.

The Cilium installation used Kubernetes IPAM, kube-proxy replacement disabled,
Talos's existing cgroup v2 mount, and a capability set without `SYS_MODULE`.
Keep those values when moving Cilium under Flux management.

The one-time installation command was:

```sh
helm upgrade --install cilium cilium/cilium \
  --namespace kube-system \
  --version 1.20.1 \
  --reuse-values \
  --set ipam.mode=kubernetes \
  --set kubeProxyReplacement=false \
  --set bpf.hostLegacyRouting=true \
  --set cgroup.autoMount.enabled=false \
  --set cgroup.hostRoot=/sys/fs/cgroup \
  --set securityContext.capabilities.ciliumAgent="{CHOWN,KILL,NET_ADMIN,NET_RAW,IPC_LOCK,SYS_ADMIN,SYS_RESOURCE,DAC_OVERRIDE,FOWNER,SETGID,SETUID}" \
  --set securityContext.capabilities.cleanCiliumState="{NET_ADMIN,SYS_ADMIN,SYS_RESOURCE}"
```

After bootstrap, Cilium is owned by Flux from `infrastructure/cilium`. The
HelmRelease preserves the bootstrap IPAM, kube-proxy, cgroup, routing, and
capability settings and additionally enables Hubble, Hubble Relay, and their
Prometheus metrics. Do not run ad-hoc Helm upgrades after Flux takes ownership.

Hubble Relay is cluster-internal. From a trusted workstation with the Cilium
and Hubble CLIs installed, inspect flows through a local port-forward:

```sh
cilium status
cilium hubble port-forward
hubble status
hubble observe
```

Do not publish Hubble Relay through Cloudflare, a NodePort, or a load balancer.

## Storage

The cluster currently uses Rancher's local-path provisioner v0.0.36. Its
`local-path` StorageClass writes to `/var/mnt/local-path` on this node, is not
the default class, and has `Retain` reclaim policy. Kite PostgreSQL requests a
2 GiB `ReadWriteOnce` volume and LiteLLM PostgreSQL requests 5 GiB. Twenty adds
node-local `ReadWriteOnce` PVCs for PostgreSQL (10 GiB), Redis (1 GiB), and
private MinIO object storage (10 GiB). This data is neither replicated nor a
backup. Preserve the database and object-storage PVCs and copy their data to
an off-node backup target before replacing or reinstalling the node. Twenty
recovery order is: restore PostgreSQL, restore MinIO data, then deploy Twenty
with the unchanged `ENCRYPTION_KEY`; losing that key makes database-encrypted
Twenty data unrecoverable.

Longhorn remains intentionally undeployed. Before introducing it, decide the
dedicated data disk, Talos mount/UserVolumeConfig, replica count appropriate
for the eventual node count, and backup target.

## Cloudflare Tunnel and applications

The `cloudflare-tunnel` Flux Kustomization deploys two `cloudflared` replicas
using a SOPS-encrypted tunnel token. The public hostname and service mapping
are configured in the Cloudflare dashboard. The tunnel connects outbound to
the cluster; no NodePort, LoadBalancer, Kubernetes Ingress, Gateway, Traefik,
or Caddy is required for Kite or LiteLLM.

The `kite` Flux Kustomization waits for the storage Kustomization. Kite runs
one replica with anonymous users disabled, uses the standalone PostgreSQL
HelmRelease, and has its chart Ingress and Gateway disabled. The PostgreSQL
credentials and Kite encryption key are SOPS-encrypted and must never be
decoded into Git or logs.

The dashboard-managed tunnel should also map `grafana.noel.fyi` to the stable
in-cluster service `http://grafana.monitoring.svc.cluster.local:80`. Grafana is
the only observability UI intended for public routing. Prometheus, Alertmanager,
Loki, Alloy, and Hubble Relay remain cluster-internal. Protect Grafana with a
Cloudflare Access policy in addition to its generated administrator password.

The dashboard-managed tunnel should map `malg.noel.fyi` to the frontend
service `http://frontend.malg.svc.cluster.local:80`. The frontend serves the
Malg UI and proxies its same-origin `/api/` requests to the cluster-internal
API service; do not expose the API separately.

MALG image automation scans the API/worker and frontend registries every five
minutes and narrows its setters to `infrastructure/malg`. It opens an update on
`flux/malg-image` and auto-merges after `static-checks` passes with a matching
head commit. The branch can be reused by Flux. Its PRs use merge commits so
the next update retains the ancestry of changes already merged into `main`.
The branch push workflow dispatches PR handling to the workflow on current
`main`, preventing an old branch copy from restoring an outdated merge policy.

MALG backend and frontend images are immutable digest-pinned artifacts sharing
one semantic tag. The deployment checker rejects mixed tags, missing workloads,
release metadata, and unsafe migration settings. The migration Job runs
`alembic upgrade head` using the bundled image migration graph, while API and
worker startup waits for that schema. Its force annotation and the CRM schema
Kustomization's `force: true` rerun Jobs for changed images. Runtime CRM
contract compatibility checks remain in place during rolling updates.

The dashboard-managed tunnel should map `ai.noel.fyi` to
`http://litellm.litellm.svc.cluster.local:4000`. Only the proxy port belongs on
that route. LiteLLM authenticates API traffic, including `/metrics`, with its
master or virtual keys. If Cloudflare Access is added for the administrator UI,
scope it so it does not unintentionally block authenticated API clients.

Twenty is deployed as a single-workspace, single-replica release in the
`twenty` namespace. Its PostgreSQL, Redis, and private MinIO data use
node-local `Retain` PVCs; no MinIO API or console route is public. Before
reconciliation, edit `infrastructure/twenty/twenty-runtime.sops.yaml` with
SOPS and replace the encrypted SMTP placeholder with the existing Proton token
for `ai@noel.fyi`:

```sh
SOPS_EDITOR="$EDITOR" sops infrastructure/twenty/twenty-runtime.sops.yaml
```

Keep `ENCRYPTION_KEY` unchanged for the lifetime of the workspace. The
dashboard-managed Cloudflare Tunnel should map `twenty.noel.fyi` to
`http://twenty.twenty.svc.cluster.local:3000`; this repository deliberately
does not create an Ingress, Gateway, NodePort, LoadBalancer, or separate API
hostname.

## Cloudflare MCP through LiteLLM

LiteLLM registers Cloudflare's API MCP server as `cloudflare`. LiteLLM holds
the Cloudflare credential; callers use a LiteLLM key permitted to access that
server. All authorized callers share the permissions of the Cloudflare token.
Cloudflare's tools can make changes if that token permits them.

Before reconciling this configuration, create a Cloudflare API token scoped to
the account, resources, and permissions required for the planned tests. Add
it as `CLOUDFLARE_MCP_TOKEN` in `stringData` in the SOPS-encrypted
`infrastructure/litellm/litellm-runtime.sops.yaml` Secret using the SOPS editor
workflow below. Do not put the token in Git unencrypted or in logs. The token
is loaded into LiteLLM's environment; after updating the Secret, restart the
LiteLLM deployment as described below. Deploy the encrypted secret and gateway
configuration together.

To test later, grant a dedicated LiteLLM key access to `cloudflare`, then use
an MCP client with streamable HTTP at `https://ai.noel.fyi/cloudflare/mcp`
and `x-litellm-api-key: Bearer <LiteLLM key>`. List tools and try a read-only
operation within the token's permissions. Grant Alice access separately when
her MCP client is configured; registration alone does not grant her access.
This integration has not been live-tested.

## LiteLLM proxy

The `litellm` Flux Kustomization waits for storage and Cilium. It installs one
LiteLLM proxy worker, a standalone PostgreSQL database, standalone Redis, the
Solheim-backed `qwen4-35b-a3b` chat model, and the OpenRouter-backed
`deepseek/deepseek-v4.1-flash-1017` and `deepseek/deepseek-v4.1-flash-1214`
models. The 1214 entry is the December coding-agent refresh with parallel tool
calling; LiteLLM advertises its 1,048,576-token context with up to 393,216
completion tokens reserved, so clients opt in by requesting that model name.
The 1017 entry remains available so existing clients keep working. The Qwen
model routes OpenAI-compatible chat requests to Solheim over HTTPS and reads
`SOLHEIM_API_KEY` from the `litellm-runtime` Secret. Its LiteLLM metadata
advertises a 262,144-token context window and permits up to twelve concurrent
upstream requests. Solheim upgraded the previous `qwen3.8-27b` model to
`qwen4-35b-a3b` at no cost. LiteLLM keeps the old model name as a compatibility
entry and falls back to `qwen4-35b-a3b` when Solheim rejects it, so existing
clients keep working while they migrate. Solheim's Coder+ service is a flat plan
with unlimited fair-use tokens, so the model is configured with zero input and
output cost per token and LiteLLM records estimated request spend of $0. Those
spend-log records are therefore useful for request accounting, not for
provider-billing reconciliation; a real per-token rate would need to be added
if the endpoint ever becomes metered. LiteLLM stores these records in
PostgreSQL and includes prompt and response content in new spend-log records so
requests can be traced in the administrator UI. Treat these records and
database backups as sensitive data.

The OpenRouter models read `OPENROUTER_API_KEY` from the same Secret and bill
the per-request cost OpenRouter returns.

PostgreSQL persists LiteLLM users, keys, budgets, and spend records on a 5 GiB
`local-path` volume. Redis is password-protected but intentionally ephemeral:
it backs shared virtual-key authentication and opt-in response caching, and can
be rebuilt after a pod or node restart. Response caching has a ten-minute TTL
and `default_off` mode, so a caller must explicitly send
`"cache": {"use-cache": true}`. This avoids silently caching sensitive or
agentic requests while keeping the facility ready for suitable workloads.


The SOPS-encrypted `litellm-runtime` Secret contains a generated master key,
stable salt, generated administrator password, and an SMTP password
placeholder. It also supplies provider credentials referenced by the
Git-owned model configuration. Before enabling the Solheim-backed
`qwen4-35b-a3b` model or sending invitations, edit it from a trusted
workstation:

```sh
SOPS_EDITOR="$EDITOR" sops infrastructure/litellm/litellm-runtime.sops.yaml
```

Add a `stringData` mapping containing `SOLHEIM_API_KEY` with the plain Solheim
API key; SOPS encrypts that mapping before it reaches Git. Replace only
`SMTP_PASSWORD: REPLACE_WITH_PROTON_SMTP_TOKEN` with the Proton SMTP token for
`ai@noel.fyi` when invitation email is needed. Commit, push, and wait for Flux
to apply the Secret. Because an external Secret update does not alter the
Helm-rendered pod template, perform a controlled restart and wait for it to
finish:

```sh
kubectl rollout restart deployment/litellm -n litellm
kubectl rollout status deployment/litellm -n litellm
```

Keep `LITELLM_SALT_KEY` stable: changing it makes existing hashed credentials
unusable. The local administrator username is `admin`; obtain its generated
password through the same trusted SOPS workflow and do not use the master key
as an everyday client credential. Invite users with the least-privileged
suitable LiteLLM role and issue virtual keys with explicit model access,
budgets, and rate limits once models exist. Invitation and key-notification
emails do not include API key material; users retrieve keys from the
authenticated UI.

## Tailscale travel exit node

The `tailscale` Flux Kustomization installs the official Tailscale Kubernetes
Operator. Once its CustomResourceDefinitions are ready, the dependent
`tailscale-exit-node` Kustomization creates one `sisyphus-exit` Connector. The
Connector is a single pod that advertises itself as an exit node: a travel
device explicitly selecting it sends internet-bound traffic through the
cluster and exits through the server's Netcup public address.

Talos itself does not run Tailscale and its own traffic is unaffected. The
Connector intentionally has no subnet routes, Tailscale Ingress, Funnel,
cluster Egress service, or Kubernetes API proxy, so it is not a path into the
node or cluster workloads. The single-node cluster is not highly available;
the exit node is unavailable during node, CNI, operator, or provider outages.

Before Flux can authenticate the operator, edit
`infrastructure/tailscale/operator-oauth.sops.yaml` through SOPS and replace
both placeholders with a Tailscale OAuth client ID and secret. Create that
client with write access limited to `General/Services`, `Devices/Core`, and
`Keys/Auth Keys`, scoped to `tag:k8s-operator`.

The tailnet policy must define `tag:k8s-operator` and
`tag:sisyphus-exit`, let the operator own the Connector tag, auto-approve the
exit-node tag, and grant only the intended travel user or group access to
`autogroup:internet`. Do not grant that user access to `tag:sisyphus-exit`.
For example, merge the following into the existing tailnet policy, replacing
`group:travel@example.com` with the actual restricted group:

```jsonc
{
  "tagOwners": {
    "tag:k8s-operator": [],
    "tag:sisyphus-exit": ["tag:k8s-operator"],
  },
  "autoApprovers": {
    "exitNode": ["tag:sisyphus-exit"],
  },
  "grants": [
    {
      "src": ["group:travel@example.com"],
      "dst": ["autogroup:internet"],
      "ip": ["*"],
    },
  ],
}
```

After reconciliation, verify `kubectl -n tailscale get connector sisyphus-exit`
reports `ConnectorReady` and an exit node. Then select `sisyphus-exit` in the
Tailscale client on each travel device and verify its public IP has changed to
the Netcup server address. Selecting an exit node is explicit per client;
normal node and workload egress remains direct.

## Resource Metrics API

The `metrics-server` Flux Kustomization waits for Cilium and installs the
upstream Metrics Server Helm chart `3.14.0` (Metrics Server `0.9.0`) in
`kube-system`. It runs one replica with a ClusterIP service and requires no
persistent storage or public route. It provides `metrics.k8s.io` for
`kubectl top`, resource metrics in Kubernetes dashboards, and CPU/memory HPA.
Prometheus and kube-state-metrics serve separate observability purposes.

The current Talos kubelet serving certificate uses a node-local CA and contains
only a hostname SAN. Metrics Server therefore uses `--kubelet-insecure-tls`:
kubelet traffic remains encrypted and authenticated with its service account,
but the kubelet server certificate is not verified. Remove this flag after
configuring CA-signed kubelet serving certificates through Talos and arranging
approval/renewal of their serving CSRs. The chart retains its upstream default
self-signed Metrics Server API certificate and APIService TLS verification
bypass; neither endpoint is exposed publicly.

After the change reaches `main`, verify reconciliation and actual metrics:

```sh
flux get kustomizations metrics-server --namespace flux-system
flux get helmreleases metrics-server --namespace kube-system
kubectl wait --for=condition=Available apiservice/v1beta1.metrics.k8s.io --timeout=2m
kubectl top nodes
kubectl top pods --all-namespaces
```

## Observability

The `observability` Flux Kustomization depends on storage and Cilium and
installs pinned Prometheus community, Grafana community, and Grafana charts:

- kube-prometheus-stack with Prometheus, Alertmanager, Grafana,
  kube-state-metrics, and node-exporter;
- Loki in one-replica monolithic mode with filesystem storage;
- Grafana Alloy as a DaemonSet collecting Kubernetes container logs.

The chart's scheduler, controller-manager, kube-proxy, and etcd ServiceMonitors
are disabled because those Talos-managed components do not expose their metrics
to the pod network in the current machine configuration. Kubernetes API,
kubelet, cAdvisor, node, Cilium, Hubble, Flux, cloudflared, and observability
component targets remain enabled.

The `observability-config` Kustomization waits for `observability` so the
Prometheus Operator CRDs exist before ServiceMonitors, PodMonitors, and
PrometheusRules are applied. It also provisions the Loki data source, the
Sisyphus overview dashboard, initial platform alerts, a cluster-internal
LiteLLM metrics scrape, and the monitoring namespace Cilium policy. The
ServiceMonitor runs in the `litellm` namespace, reads the master key from the
local SOPS-managed Secret, and uses it to authenticate `/metrics` scrapes.

Persistent observability data uses explicit `local-path` volumes:

- Prometheus: 20 GiB, seven-day time retention, 15 GiB size retention;
- Loki: 20 GiB, seven-day retention;
- Grafana: 2 GiB;
- Alertmanager: 1 GiB.

These volumes use `Retain`, but they remain on the single node and are neither
replicated nor backed up. Dashboards and data-source definitions belong in Git;
metrics and logs are disposable during node recovery unless an off-node backup
or remote storage target is added later.

Alertmanager initially routes to a null receiver so the stack can evaluate and
display alerts without embedding an undecided notification credential. Add a
SOPS-encrypted external receiver before treating alert delivery as operational.

Grafana credentials are stored only in
`infrastructure/observability/grafana-admin.sops.yaml`. To rotate the password,
edit that file with SOPS, let Flux reconcile it, and restart the Grafana
StatefulSet through a declarative rollout change or a controlled operational
restart. Never put the decoded value into Helm values or documentation.

## Network policy and firewall boundary

Cilium is the active CNI, but kube-proxy remains enabled and kube-proxy
replacement is disabled. There is no cluster-wide default-deny Cilium policy
or Talos ingress-firewall configuration. Workload-specific policies protect
LiteLLM, its PostgreSQL and Redis services, monitoring, and portfolio staging;
other workloads are not implicitly restricted. The LiteLLM proxy accepts
traffic from `cloudflared` and Prometheus on port 4000, reaches only cluster
DNS, its database and cache, Proton SMTP, and permitted external HTTPS
endpoints. The Netcup/provider firewall remains the public origin boundary.
Keep public HTTP/HTTPS, NodePorts, and cluster-internal ports blocked; allow
only restricted administration and stateful return traffic.

## Secrets

SOPS uses two public age recipients: Noel's personal key and the Flux cluster
key. Private keys are stored outside the repository and backed up separately.
The Flux private key is seeded into `flux-system/sops-age` once, out of band,
before Flux reconciles encrypted manifests.

Never paste `talosconfig`, the generated machine configuration, age private
keys, or decoded Kubernetes secrets into an issue, chat, or commit.

## Remaining platform work

Remaining work includes:

1. application-specific network policies informed by Hubble observations;
2. an external Alertmanager notification receiver;
3. off-node etcd, Kite and LiteLLM PostgreSQL, metrics, and log recovery
   arrangements;
4. Longhorn with a dedicated data volume, replica policy, and off-cluster
   backups.

Longhorn is not ready to deploy while only `/dev/vda` is available as both the
Talos system disk and the only visible storage device. A separate data volume,
Talos `UserVolumeConfig`, kubelet `rshared` mount, and backup target must be
decided first.

## Dependency and image update workflow

Renovate runs as the GitHub App for this repository. It opens pull requests for
Helm chart versions, Kubernetes container images, GitHub Actions, and Python
tooling. It must not receive cluster credentials or SOPS private keys. Flux
exclusively manages portfolio staging, MALG, and Twenty image revisions through
`flux/portfolio-staging-image`, `flux/malg-image`, and `flux/twenty-image`.
The generated branches dispatch PR handling to the workflow on current `main`.
That workflow allows only the expected image manifest files and requests merge
commits for all three branches. It merges current `main` into a generated
branch when needed so required checks run against an up-to-date base. The
required `static-checks` gate controls their merges. Each push to `main` also
rechecks pending image branches, so merging one PR cannot leave another waiting
for a manual branch update.

### Flux PR GitHub App

PR creation, branch updates, and auto-merge use a dedicated GitHub App token.
The built-in `GITHUB_TOKEN` causes PR validation to require manual workflow
approval, independently of the first-time-contributor policy.

One-time setup:

1. Register a private GitHub App on `NoxelS`, with webhooks disabled and only
   repository **Contents: read and write**, **Pull requests: read and write**,
   and the mandatory **Metadata: read** permission.
2. Install it on **only `NoxelS/sisyphus`**. Do not grant branch-protection bypass.
3. Set the Sisyphus Actions variable `FLUX_APP_CLIENT_ID` to its Client ID.
4. Generate an App private key and store it as the Sisyphus Actions secret
   `FLUX_APP_PRIVATE_KEY`. Transfer the downloaded PEM through standard input,
   for example `gh secret set FLUX_APP_PRIVATE_KEY --repo NoxelS/sisyphus < /path/to/key.pem`.
   Keep keys out of Git, command arguments, terminal output, and chat.

The workflow mints a short-lived token restricted to this repository and revokes
it when the job finishes. It never checks out PR code with the App credential.
Only the `main` workflow handles PRs; Flux pushes dispatch to that version.
App-authenticated updates can trigger workflows themselves, so PR handling is
serialized per branch without cancelling an in-progress branch update.

After setup, merge the workflow change and verify a new MALG image PR runs
`static-checks` without approval, auto-merges, and reaches Ready in Flux with
the matching backend and frontend version. An already approval-blocked run may
still need a one-time approval or a fresh App-authenticated branch update.
A successful image publication alone does not establish deployment success.
To rotate the key, replace the Actions secret before revoking the old App key;
removing the installation or secret stops unattended PR management.

Renovate auto-merges minor, patch, pin, and digest updates for stateless
application images (cloudflared, SearXNG, and Lightpanda) and the Kite
chart. It groups LiteLLM chart and application image updates into one PR; the
validation workflow requires a digest-pinned application image at least as new
as the chart, since LiteLLM application releases can be newer than the latest
chart. Renovate's short-lived branches may squash-merge after `static-checks`.
Major upgrades, Talos, Kubernetes, Cilium, Tailscale, observability charts,
storage, and database changes remain for review. No automation pushes directly
to `main`.

LiteLLM's Bitnami PostgreSQL and Redis images keep their immutable digest in
`image.tag` as `latest@sha256:...`, with `image.digest: ""` explicitly disabling
the chart's higher-priority digest override. Renovate updates the tag field;
a second, nonempty `image.digest` would silently keep deploying the old image.
The LiteLLM validation check rejects nonempty overrides and unpinned images.
Before merging an image update, inspect the application version at both digests
because `latest` can cross major versions, and render the digest-pinned chart
with the repository values to verify its effective image and unchanged volume
configuration. Persistent PostgreSQL updates need a recoverable backup; major
versions additionally need a tested migration and rollback procedure.

The three existing Flux branches were aligned to `main` on 2026-10-01 after
verifying their generated image manifests had no unmerged changes. If an older
branch is restored, verify its image changes and synchronize it with current
`main` before the next Flux push. Subsequent merge commits keep its ancestry
aligned.

Before enabling this workflow, configure GitHub branch protection for `main` to
require pull requests and the infrastructure validation workflow, disallow
force pushes, and restrict the Flux deploy key to its automation branch.

## Cloud Colony session storage

Kevin (the existing Alpha workload) and the retired Beta each have a separate 1 GiB `local-path` PVC for SQLite session
state. They run one replica with `Recreate` so normal rollouts stop the old
writer before starting the replacement. `ReadWriteOnce` permits multiple pods
on the same node, so do not start a second writer or scale either deployment.

The retained volumes are node-local, not replicated or backed up. Back up the
SQLite databases consistently, including any WAL state, to an off-node target;
restore each colonist's data to its own claim before starting it after node
loss or reinstallation. Removing a PVC from Flux deletes the claim; the storage
class retains the underlying volume for manual recovery.

The `colonist-alpha` Deployment and PVC retain their internal names to preserve
Kevin’s existing SQLite volume and single-writer rollout. The Beta PVC remains
managed for recovery after its Deployment is removed; do not delete it without
a verified backup. Confirm that Alpha conversations are accessible after the
identity change before relying on them.
