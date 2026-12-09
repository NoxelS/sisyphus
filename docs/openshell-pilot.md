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

## Recorded checks

On December 9, 2026 both Alice and Bob reached the workload-start phase. Both exited during OpenShell's same-UID task-memory probe. `process_vm_readv` returned `EPERM` and `/proc/<tid>/mem` returned `EACCES`. Talos reported `kernel.yama.ptrace_scope=2` on the single node. Both Kubernetes Sandbox resources reported `PodFailed` while the OpenShell API still reported provisioning. The rollout withdrew the two pilot routes and left the gateway private.

LiteLLM returned HTTP 401 for a deliberately invalid dummy key and HTTP 200 on `GET /v1/models` with each agent's scoped key. The real credentials were registered with OpenShell as provider credentials. Neither sandbox reached the point where it could demonstrate placeholder substitution.

Once the runtime passes its startup probe, use a unique LiteLLM profile ID per colonist. The merged Cloud Colony command lints the profile before updating it and the gateway rejects linting an ID that already exists. Supply the actual scoped key to the provider in the operator environment. The workload should receive the OpenShell-generated placeholder as `LITELLM_API_KEY`.

Verify both agents can authenticate with that placeholder in the sandbox, then confirm LiteLLM directly rejects the placeholder. Print only HTTP status and whether the in-sandbox value differs from the original key. Exercise each tool with a small file under `/sandbox`, use different values at the same path for Alice and Bob, and confirm writes to `/app` fail. Apply the Bob probe rule as a temporary overlay on the base policy, compare the same `GET /pilot-probe` request from both agents, then remove the rule and verify denial for both. Restore LiteLLM routes after the boundary checks pass and verify reciprocal A2A delegation.

[NVIDIA OpenShell runtime requirements](https://docs.nvidia.com/openshell/v0.1.12/about/support-matrix)
