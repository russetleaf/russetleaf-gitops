# Runbook: StagingLeftRunning

- **Alert:** `StagingLeftRunning`
- **Severity:** warning
- **Components:** the staging Applications `mariadb-staging` and `wordpress-staging`, and the workflow `staging-test` (step 5.6)
- **Related decisions:** [ADR 1029](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1029-on-demand-staging/), [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/)

> [!NOTE]
> Not yet checked by the verifier.

## Summary

A staging Application has been deployed for 3 hours. A `staging-test` run takes under two hours and ends by deleting both staging Applications with cascade, so a run died before its cleanup (a runner pod killed, a cancelled run), or someone synced staging by hand.

## Symptoms

`StagingLeftRunning` in `#rl-onprem-staging`, naming the Application. Often no `staging-test` result was posted for the last run.

## Impact

**SEV4**: the site is not affected. Staging holds the scrubbed copy of production's data, which the run should have deleted, and its pods take memory on `rl-onprem-cp01` beside production.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`, Expected: `Connection successfully activated`) and the operator's kubeconfig; `argocd ... --core` needs the context's namespace set once: `kubectl config set-context --current --namespace=argocd`. They change nothing:

```bash
argocd app list --core --project staging
kubectl -n wordpress-staging get all,pvc,mariadb,restores
gh run list -R russetleaf/russetleaf-onprem-jobs --workflow staging-test.yml --limit 3
```

Expected: the staging Applications with their sync and health status; what is still deployed in `wordpress-staging`; the last three runs. A run `in_progress` means a test is still running (the alert's 3 hours is then a stuck step): wait for it, or cancel it on GitHub and go on.

## Likely causes

- A run whose runner pod was deleted or evicted before its cleanup step.
- A run cancelled on GitHub during a step that cleanup does not follow.
- A sync by hand outside the workflow.

## Fixes

- **Delete what was left** (risk low, reversible: the next run recreates staging from Git and the newest backup; command). Delete WordPress first, then the database, each with cascade, which waits until its resources are gone; the root Application then recreates both, not synced:

    ```bash
    argocd app delete wordpress-staging --core --cascade --yes
    argocd app delete mariadb-staging --core --cascade --yes
    kubectl -n wordpress-staging get all,pvc,mariadb,restores
    argocd app list --core --project staging
    ```

    Expected: each deletion ends without an error; `No resources found in wordpress-staging namespace.`; both Applications listed again, `OutOfSync` and `Missing`.
- **A Job left behind** (`staging-scrub`, `staging-smoke` or `staging-zap`): `kubectl -n wordpress-staging delete job <name>`.

## Escalation

None: staging serves no visitors. If deletion hangs on a finalizer, follow Argo CD's own documentation for an Application stuck in deletion, and record what was done in the incident thread.
