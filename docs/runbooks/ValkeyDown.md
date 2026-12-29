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

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **The pod:** `kubectl -n wordpress get pods -l app.kubernetes.io/name=valkey`, then `kubectl -n wordpress logs deployment/valkey -c valkey --tail=50` and `-c init` (the init container writes the ACL file and logs `ERROR: No password found for user ...` if a key is missing).
2. **The exporter:** `kubectl -n wordpress logs deployment/valkey -c metrics --tail=50`; `WRONGPASS` means its password and the ACL file differ.
3. **The passwords' Secret:** `kubectl -n wordpress get externalsecret valkey-users` (`SecretSynced`) and `kubectl -n wordpress get secret valkey-users -o json | jq -r '.data | keys | join(" ")'` (`admin default exporter wordpress`).

## Likely causes

- New passwords in `valkey-users` that the running pod has not loaded: the ExternalSecret was changed (its labels or annotations, in Git or by hand) without the rotation job's restart.
- The pod cannot start (an image or configuration change).

## Fixes

- **Passwords out of step** (risk low, command): restart Valkey so its init container loads the passwords in `valkey-users`, `kubectl -n wordpress rollout restart deployment/valkey`, then restart WordPress so it reads its own (`kubectl -n wordpress rollout restart deployment/wordpress`, once it exists). The cache starts empty, as after any restart. Follow each with `kubectl -n wordpress rollout status deployment/<name>`.

    **Expected:** `deployment.apps/valkey restarted`; then the rollout status ends `successfully rolled out`; Check 1 shows the pod `Running` with every container ready, Check 2 no `WRONGPASS`, and the alert resolves. The same for `wordpress`.

- **A bad change** (risk low, reversible, Git): revert it.

    **Expected:** once Argo CD has applied the revert, Check 1 shows the pod `Running` with every container ready, and Check 3 the ExternalSecret `SecretSynced`, `READY` `True`.

## Escalation

None: the site stays up. If WordPress errors instead of falling back, treat it as SEV2.

## Related

[`ValkeyMemoryNearLimit.md`](ValkeyMemoryNearLimit.md), [`SecretRotationFailed.md`](SecretRotationFailed.md).
