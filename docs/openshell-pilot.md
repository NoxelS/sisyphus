# OpenShell pilot on Sisyphus

Flux owns the OpenShell 0.1.12 gateway, Agent Sandbox controller and private A2A relay. The gateway uses a single SQLite PVC on `local-path`. The colonist configs and policy for Alice and Bob live in [the pilot directory](../infrastructure/openshell/pilot/). OpenShell provisions the sandboxes separately from Flux.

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
commit `6af877f` or a compatible later version and OpenShell CLI 0.1.12. Set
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
  --image ghcr.io/noxels/cloud-colony-colonist:sha-6af877f6f490caac45b3dba24c1136f02c001990@sha256:f8667ec318dc65d09a49f1b57200dc22d3db256563bc90aa409bc4f3d3c83534
```

Cloud Colony checks the sandbox's ownership before replacing it. The pinned
OpenShell gateway rejects linting an already-existing profile ID; if a profile
already exists, inspect it and use a fresh per-colonist profile ID instead of
assuming this command is repeatable. Keep separate providers and keys for Alice
and Bob. Once each sandbox is Ready, send it a test prompt and confirm Lens
receives spans under `cloud-colony-alice` or `cloud-colony-bob`. Inspect export
errors and the supervisor policy if spans do not appear. This has not been live
verified for this change.

## Conversation storage

Alice and Bob keep conversation history in separate SQLite databases at
`/sandbox/sessions.sqlite` on their OpenShell workspace PVCs. Stop/start
retains the workspace. Before deleting or recreating a sandbox, stop writes
and back up its SQLite state consistently, including any WAL state. Restore
the database to its own sandbox before accepting new requests. The workspace
is node-local and needs an off-node backup to survive node loss.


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
