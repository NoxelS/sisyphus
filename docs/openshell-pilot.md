# OpenShell pilot on Sisyphus

Flux owns the OpenShell 0.1.12 gateway, Agent Sandbox controller and private A2A relay. The gateway uses a single SQLite PVC on `local-path`. The colonist configs and policy for Alice, Bob, Claire and David live in [the pilot directory](../infrastructure/openshell/pilot/). OpenShell provisions the sandboxes separately from Flux.

## Connect from a workstation

Use an OpenShell 0.1.12 CLI. Start the private tunnel in one terminal.

```sh
kubectl --context admin@sisyphus -n openshell port-forward --address 127.0.0.1 svc/openshell 18080:8080
```

Use a dedicated local gateway registration and install its client bundle. The command stores certificate files with private permissions.

```sh
(
  set -eu
  umask 077
  cert_dir="${XDG_CONFIG_HOME:-$HOME/.config}/openshell/gateways/sisyphus/mtls"
  mkdir -p "$cert_dir"
  chmod 700 "$cert_dir"
  for field in ca.crt tls.crt tls.key; do
    kubectl --context admin@sisyphus -n openshell get secret openshell-client-tls -o json \
      | jq -er --arg field "$field" '.data[$field]' \
      | openssl base64 -d -A > "$cert_dir/$field"
  done
  openshell gateway add https://127.0.0.1:18080 --local --name sisyphus
)
openshell -g sisyphus sandbox list
openshell -g sisyphus term
```

For a browser view, start the verified WebUI v0.4.0 against the same CLI registry with `openshell-webui --read-only --addr 127.0.0.1:18787`. Open <http://127.0.0.1:18787> and select Sisyphus. The read-only WebUI sandbox listing was verified against the live gateway.

## Chat from a terminal

Use a LiteLLM key with access to the pilot agents. The client reads `LITELLM_API_KEY` or prompts for the key without echoing it.

```sh
python3 scripts/colonist-chat.py alice
python3 scripts/colonist-chat.py bob "What is 19 plus 24?"
```

Press Ctrl-D or type `/quit` to leave interactive mode.

## Lens tracing

The Git-managed Lens ingress rule allows the OpenShell supervisor pods to reach
TCP 4318. The pilot policy and per-colonist profiles restrict sandbox requests
to `POST /v1/traces` and broker the tracing credential. Flux does not update
sandbox policies or attach profiles: each sandbox must be recreated separately
after the Lens policy is reconciled. Recreation causes an interruption and may
remove sandbox-local data; preserve any needed workspace data first.

From a trusted workstation connected to the Sisyphus gateway, use Cloud Colony
commit `f187997` or a compatible later version and OpenShell CLI 0.1.12. Set
`LITELLM_API_KEY` to the respective colonist's scoped key and
`LITELLM_TRACING_KEY` to the Lens ingestion service token in the operator's
environment; do not put either in a command argument or Git. Run the following
once for each colonist, changing `pilot_name` and the scoped LiteLLM key between
runs. `SISYPHUS_REPO` is the absolute checkout path and `CLOUD_COLONY_REPO` is
the Cloud Colony checkout path.

```sh
export OPENSHELL_GATEWAY=sisyphus
export LITELLM_BASE_URL=http://litellm.litellm.svc.cluster.local:4000/v1
export LENS_OTLP_ENDPOINT=http://lens.lens.svc.cluster.local:4318/v1/traces
pilot_name=alice
pnpm --dir "$CLOUD_COLONY_REPO" colonist sandbox \
  --config "$SISYPHUS_REPO/infrastructure/openshell/pilot/$pilot_name.yaml" \
  --policy "$SISYPHUS_REPO/infrastructure/openshell/pilot/policy.yaml" \
  --profile "$SISYPHUS_REPO/infrastructure/openshell/pilot/profiles/$pilot_name-litellm.yaml" \
  --profile "$SISYPHUS_REPO/infrastructure/openshell/pilot/profiles/$pilot_name-lens.yaml" \
  --image ghcr.io/noxels/cloud-colony-colonist:sha-f1879972065fef759db82e82e4888d154af85152-48788262827-2-amd64@sha256:8e2d15cb2b4a1a9acb8d362f0330c9f8215a034fcf9df6f7833a2e21e75aff29
```

Cloud Colony checks the sandbox's ownership before replacing it. The pinned
OpenShell gateway rejects linting an already-existing profile ID; if a profile
already exists, inspect it and use a fresh per-colonist profile ID instead of
assuming this command is repeatable. Keep separate providers and keys for each
colonist. Once each sandbox is Ready, send it a test prompt and confirm Lens
receives spans under `cloud-colony-<name>`. Inspect export
errors and the supervisor policy if spans do not appear. This has not been live
verified for this change.

## Rollout and recovery

The image above is the temporary AMD64 build: its CI build, smoke test and scan
passed, but SBOM attestation failed during a Rekor outage. Replace it with a
fully published image digest when available. The gateway chart remains pinned
to 0.1.12; use the matching CLI and recheck compatibility before upgrading it.

After the Git changes are merged, wait for Flux to reconcile LiteLLM, the relay
and the colony. Before replacing Alice or Bob, stop new traffic, wait for active
turns, and back up each sandbox workspace including its SQLite database to a
separate secure location. Deleting a sandbox may delete its workspace PVC.
Recreate the sandboxes one at a time, restore their files and verify ownership
and session recall before accepting traffic. Create Claire and David with their
own providers, scoped keys, profiles and workspace. Never reuse another agent's
credential. Confirm available node resources and storage before adding them.

Grant each sandbox key LiteLLM registry access and A2A access to the other three
sandbox agents. Grant Kevin's key access to all four. Confirm `GET /v1/agents`
and actual calls using each key without logging the keys. Discovery occurs only
at startup: after registrations and grants are ready, restart each colonist and
check its peer list. Validate a model-initiated peer call, streaming through the
relay, Lens traces, workspace isolation and conversation recall after restart.
The peer tool blocks immediate callbacks but longer cycles remain possible.
Old `metadata.delegate` callers must switch to normal A2A messages.

## LiteLLM model metadata access

The LiteLLM profiles allow `GET /model/info` so Cloud Colony can resolve its
configured automatic model limits and reasoning support. OpenShell providers
and their profiles are managed independently of Flux: after this change is
merged, update the active profile attached to each sandbox and verify that the
supervisor has applied it. Some existing providers use legacy profile IDs
`colony-litellm` and `colony-litellm-bob`; preserve their other rules and
credentials when updating them. Restart the colonist after the profile is
applied and verify model metadata access and startup logs.

## Talos runtime setting

On Sisyphus, OpenShell 0.1.12 requires `kernel.yama.ptrace_scope=1` for its unprivileged parent-to-child task-memory access. The initial pilot at scope 2 failed the startup probe for both workloads. The operator approved keeping scope 1 on this node. Keep the following setting when regenerating the Talos machine configuration.

```yaml
machine:
  sysctls:
    kernel.yama.ptrace_scope: "1"
```

Check the effective value with `talosctl read /proc/sys/kernel/yama/ptrace_scope` using the Sisyphus admin context. Raising the value back to 2 can block OpenShell mediation even for an already-running workload. Stop both sandboxes before restoring scope 2 and verify the host value.

## Live checks

On December 9, 2026 both sandboxes reached Ready at scope 1 and returned `43` to an authenticated A2A request asking for 19 plus 24. Use `A2A-Version: 1.0` for direct calls. The gateway also validates the Origin header for an authenticated application POST, which the LiteLLM relay sets from the sandbox hostname.

Both sandboxes authenticated to LiteLLM with the OpenShell-injected placeholder. Sending the same placeholder directly to LiteLLM returned HTTP 401, and an arbitrary dummy key failed in the sandbox. Each colonist read a unique marker, wrote and edited a file, and generated a verified checksum with Bash. Both could write in `/sandbox` and `/tmp` and received a permission error under `/app`. The two sandboxes retained different values at the same workspace path.

The same egress probe was denied for both by default. With the temporary Bob overlay, Bob got HTTP 200 and Alice was denied. Removing the overlay restored denial for both. OpenShell emitted allow and deny audit events for those decisions.

Use a unique LiteLLM profile ID per colonist. The merged Cloud Colony command lints the profile before updating it and the gateway rejects linting an ID that already exists. Supply the actual scoped key to the provider in the operator environment. The workload receives the OpenShell-generated placeholder as `LITELLM_API_KEY`.

[NVIDIA OpenShell runtime requirements](https://docs.nvidia.com/openshell/v0.1.12/about/support-matrix)
