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

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

`argocd ... --core` reads the namespace of the kubeconfig's current context, so before the first `argocd` command, note that namespace and set it to `argocd`:

```bash
kubectl config view --minify -o jsonpath='{..namespace}'; echo
kubectl config set-context --current --namespace=argocd
```

**Expected:** the current namespace (an empty line means `default`; note it, since `set-context` changes the kubeconfig itself, not only this terminal), then `Context "admin@rl-onprem" modified.` The end of [Fixes](#fixes) sets it back.

1. **The Application's state:**

    ```bash
    argocd app get <name> --core
    argocd app diff <name> --core
    ```

    **Expected:** the Application's `Sync Status` and `Health Status`, then the differences between Git and the cluster. `argocd app diff` exits with status 1 when it finds a diff (0 when there is none, 2 on an error, as its [command reference](https://argo-cd.readthedocs.io/en/stable/user-guide/commands/argocd_app_diff/) gives), so a printed diff followed by a failed exit is the expected result, not a failure of the command. `OutOfSync` with a diff: Git changed and was not applied (`cilium` syncs only by hand), or something changed the cluster outside Git. `Degraded` or `Progressing`: a resource is unhealthy; the output names it.

2. **The last sync:** `argocd app get <name> --core` shows its result and message; a failed automated sync of the same commit is not retried on its own.

    **Expected:** the last operation's phase (`Succeeded`, `Failed` or `Error`) and its message; a failure names the resource and the reason (a missing CRD, an invalid manifest).

## Likely causes

- `cilium`, which syncs only by hand, after a change merged.
- An automated sync that failed (a missing CRD, an invalid manifest) and is not retried for the same commit.
- A manual change in the cluster (`selfHeal` reverts it on Applications that have it).
- A component that crashes after a sync.

## Fixes

- **A failed or pending sync** (risk depends on the change, reversible, command): `argocd app sync <name> --core`; for `cilium`, follow the hand-off for that change (sync, then restart its operator and agents).

    **Expected:** the sync's output ends with `Sync Status:` `Synced` and `Health Status:` `Healthy`; Check 1's `argocd app diff` prints nothing and exits 0, and the alert resolves.

- **A bad change** (risk low, reversible, Git): revert the pull request.

    **Expected:** once Argo CD has applied the revert, Check 1 shows `Synced` and `Healthy` and an empty diff.

- **An emergency change outside Git:** open the pull request that records or reverts it, then turn auto-sync back on (the 24-hour rule in [`incident-response.md`](incident-response.md), and steps 4 and 5 of [`emergency-change.md`](emergency-change.md)).

    **Expected:** once it is merged and applied, Check 1 shows `Synced` and `Healthy` and an empty diff, and the alert resolves.

**Once done,** set the kubeconfig's namespace back, to the one noted in Checks if it was not `default`:

```bash
kubectl config set-context --current --namespace=default
```

**Expected:** `Context "admin@rl-onprem" modified.`

## Escalation

If the Application is `Degraded` and serves the site, follow [`SiteDown.md`](SiteDown.md).

## Related

Argo CD's notifications in `#rl-deploys`; the Cilium rollback runbook.
