# Runbook: ValkeyDown

- **Alert:** `ValkeyDown`
- **Severity:** warning
- **Components:** Valkey (the `Deployment` `valkey` in `wordpress`), its `redis_exporter` sidecar, the Secret `valkey-users`
- **Related decisions:** [ADR 1047](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1047-in-cluster-credentials-and-rotation/)

## Summary

`redis_exporter` cannot query Valkey as the ACL user `exporter`, or is not reporting, for 5 minutes. WordPress's object-cache plugin falls back to the database (graceful mode), so the site is slower but up.

## Symptoms

`ValkeyDown` in `#rl-onprem-alerts`; slower pages; more database queries.

## Impact

Degraded: **SEV3**.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **The pod:** `kubectl -n wordpress get pods -l app.kubernetes.io/name=valkey`, then `kubectl -n wordpress logs deployment/valkey -c valkey --tail=50` and `-c init` (the init container writes the ACL file and logs `ERROR: No password found for user ...` if a key is missing).
2. **The exporter:** `kubectl -n wordpress logs deployment/valkey -c metrics --tail=50`; `WRONGPASS` means its password and the ACL file differ.
3. **The passwords' Secret:** `kubectl -n wordpress get externalsecret valkey-users` (`SecretSynced`) and `kubectl -n wordpress get secret valkey-users -o json | jq -r '.data | keys | join(" ")'` (`admin default exporter wordpress`).

## Likely causes

- New passwords in `valkey-users` that the running pod has not loaded: the ExternalSecret was changed (its labels or annotations, in Git or by hand) without the rotation job's restart.
- The pod cannot start (an image or configuration change).

## Fixes

- **Passwords out of step** (risk low, command): restart Valkey so its init container loads the passwords in `valkey-users`, through Argo CD's restart action, which the `operator` role may run while it may not patch workloads in Kubernetes (step 4.7, decision 16A): in `https://deploy.russetleaf.dev`, open the Application `valkey`, select the resource `Deployment` `valkey`, then **Restart** in its actions menu (the menu is checked in kind before step 4.7 merges), or `argocd app actions run valkey restart --kind Deployment --resource-name valkey --namespace wordpress`, then restart WordPress the same way so it reads its own (the Deployment `wordpress` in namespace `wordpress`, once it exists). The cache starts empty, as after any restart.
- **A bad change** (risk low, reversible, Git): revert it.

## Escalation

None: the site stays up. If WordPress errors instead of falling back, treat it as SEV2.

## Related

[`ValkeyMemoryNearLimit.md`](ValkeyMemoryNearLimit.md), [`SecretRotationFailed.md`](SecretRotationFailed.md).
