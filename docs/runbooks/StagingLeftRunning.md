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

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`, Expected: `Connection successfully activated`), the operator's kubeconfig on the context `admin@rl-onprem`, and `gh` signed in (`gh auth status`, Expected: `Logged in to github.com account`). They read the Applications with `kubectl -n argocd` rather than `argocd ... --core`, so the kubeconfig's namespace is not changed, and they change nothing:

```bash
kubectl config current-context
kubectl -n argocd get applications.argoproj.io \
  -o jsonpath='{range .items[?(@.spec.project=="staging")]}{.metadata.name} {.status.sync.status} {.status.health.status}{"\n"}{end}'
kubectl -n wordpress-staging get all,pvc,mariadb,restores
gh run list -R russetleaf/russetleaf-onprem-jobs --workflow staging-test.yml --limit 3
```

Expected: `admin@rl-onprem`; one line for each staging Application with its sync and health status; what is still deployed in `wordpress-staging`; the last three runs. A run `in_progress` means a test is still running (the alert's 3 hours is then a stuck step): wait for it, or cancel it and go on:

```bash
id="$(gh run list -R russetleaf/russetleaf-onprem-jobs --workflow staging-test.yml --status in_progress --limit 1 --json databaseId --jq '.[0].databaseId // empty')"
if [ -z "${id}" ]; then
  echo "no run in progress"
elif gh run cancel "${id}" -R russetleaf/russetleaf-onprem-jobs; then
  echo "cancel requested: run ${id}"
else
  echo "cancel FAILED: run ${id}"
fi
```

Expected: `✓ Request to cancel workflow <id> submitted.` (the icon may print as a plain character when the output is not a terminal) and `cancel requested: run <id>`, or `no run in progress`. `cancel FAILED` (with `gh`'s error above it) means the run is still going: check the `gh` sign-in and try again. The workflow's cleanup step still runs after a cancel, as it is marked to run always.

## Likely causes

- A run whose runner pod was deleted or evicted before its cleanup step.
- A run cancelled on GitHub during a step that cleanup does not follow.
- A sync by hand outside the workflow.

## Fixes

- **Delete what was left** (risk low, reversible: the next run recreates staging from Git and the newest backup; command). Delete WordPress first, then the database. Each Application carries Argo CD's `resources-finalizer.argocd.argoproj.io`, so deleting it deletes its resources first (cascade), and `kubectl delete --wait` returns only once the Application, and so its resources, are gone; the root Application then recreates both, not synced:

    ```bash
    kubectl -n argocd delete applications.argoproj.io wordpress-staging --wait=true --timeout=10m
    kubectl -n argocd delete applications.argoproj.io mariadb-staging --wait=true --timeout=10m
    kubectl -n wordpress-staging get all,pvc,mariadb,restores
    kubectl -n argocd get applications.argoproj.io wordpress-staging mariadb-staging \
      -o jsonpath='{range .items[*]}{.metadata.name} {.status.sync.status} {.status.health.status}{"\n"}{end}'
    ```

    Expected: an `application.argoproj.io ... deleted` line for `wordpress-staging`, then for `mariadb-staging`; `No resources found in wordpress-staging namespace.`; both Applications listed again, `OutOfSync Missing` (or `NotFound` for a few seconds until the root Application recreates them; run the last command again). A `timed out waiting for the condition` means a finalizer is stuck: see Escalation.
- **A Job left behind** (`staging-scrub`, `staging-smoke` or `staging-zap`):

    ```bash
    kubectl -n wordpress-staging delete job staging-scrub staging-smoke staging-zap --ignore-not-found --wait=true
    ```

    Expected: one `job.batch "<name>" deleted` line for each Job that was there.

## Escalation

None: staging serves no visitors. If deletion hangs on a finalizer, Argo CD documents no procedure for a stuck deletion: its [App Deletion](https://argo-cd.readthedocs.io/en/stable/user-guide/app_deletion/) page only shows how to set or remove `resources-finalizer.argocd.argoproj.io`, and an Application without it is deleted without its resources (a non-cascade delete), which would leave staging's database and pods, with the restore key's Secret, running in `wordpress-staging`. So the finalizer is not removed without the operator. Record what `kubectl -n argocd get applications.argoproj.io wordpress-staging mariadb-staging -o yaml` shows under `status` and `metadata.deletionTimestamp`, and the pods still in `wordpress-staging`, in the incident thread, and bring it to the operator.
