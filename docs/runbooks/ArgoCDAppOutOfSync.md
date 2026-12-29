# Runbook: ArgoCDAppOutOfSync

- **Alert:** `ArgoCDAppOutOfSync`
- **Severity:** warning
- **Components:** Argo CD and the Application it names
- **Related decisions:** [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/)

## Summary

An Argo CD Application has not been `Synced` and `Healthy` for 15 minutes: Git and the cluster disagree, a sync failed, or a component is unhealthy.

## Symptoms

`ArgoCDAppOutOfSync` in `#rl-onprem-alerts`, naming the Application and its sync and health status; often Argo CD's own notification in `#rl-deploys`.

## Impact

Usually none at once: **SEV3**. A degraded component may make it SEV2; an emergency change outside Git keeps this alert firing on purpose until a pull request records or reverts it.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig; `argocd ... --core` needs the context's namespace set once: `kubectl config set-context --current --namespace=argocd`.

1. **The Application's state:**

    ```bash
    argocd app get <name> --core
    argocd app diff <name> --core
    ```

    `OutOfSync` with a diff: Git changed and was not applied (`cilium` syncs only by hand), or something changed the cluster outside Git. `Degraded` or `Progressing`: a resource is unhealthy; the output names it.
2. **The last sync:** `argocd app get <name> --core` shows its result and message; a failed automated sync of the same commit is not retried on its own.

## Likely causes

- `cilium`, which syncs only by hand, after a change merged.
- An automated sync that failed (a missing CRD, an invalid manifest) and is not retried for the same commit.
- A manual change in the cluster (`selfHeal` reverts it on Applications that have it).
- A component that crashes after a sync.

## Fixes

- **A failed or pending sync** (risk depends on the change, reversible, command): `argocd app sync <name> --core`; for `cilium`, follow the hand-off for that change (sync, then restart its operator and agents).
- **A bad change** (risk low, reversible, Git): revert the pull request.
- **An emergency change outside Git:** open the pull request that records or reverts it, then turn auto-sync back on (the 24-hour rule, steps 4 and 5 of [`emergency-change.md`](emergency-change.md)).

## Escalation

If the Application is `Degraded` and serves the site, follow [`SiteDown.md`](SiteDown.md).

## Related

Argo CD's notifications in `#rl-deploys`; the Cilium rollback runbook.
