# Runbook: OnlineEvalStale

- **Alert:** `OnlineEvalStale`
- **Severity:** warning
- **Components:** the Argo Workflows controller (namespace `argo-workflows`), the `CronWorkflow` `online-eval-daily` and its workflow pods (namespace `online-eval`, service account `online-eval-runner`), the LLM gateway, MLflow, WordPress's in-cluster Service, and the path that serves the run's figures to Prometheus
- **Related decisions:** [ADR 2001](https://docs.russetleaf.dev/phase-2-ai-mlops/adr/2001-mlops-lifecycle/), [ADR 2005](https://docs.russetleaf.dev/phase-2-ai-mlops/adr/2005-fine-tuning-on-a-rented-gpu/)

> [!NOTE]
> A draft, written before Phase 2 step 4.6 is built: the alert follows the rule in `platform/argo-workflows/base/rules/online-eval.yaml`, and the commands follow the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-2/4.6-online-evaluation-and-drift/) (the controller without the Argo Server, as its decision 1 recommends). They are checked against the built workflow before the runbook is rehearsed.

## Summary

No successful run of the daily online evaluation for 36 hours (one missed daily run plus half a day for a slow or retried one), or its last-success timestamp has been missing from Prometheus for 36 hours. The summarizer keeps working; what is lost is the production quality signal: `SummaryQualityDegraded` and `InputDriftDetected` work from figures that are out of date, and the champion-against-challenger comparison (step 4.9) and retraining proposals (step 4.10) wait for fresh figures.

**From deployment until the first run:** the alert fires from the rule's first deployment until the first successful run, since the timestamp does not exist yet. The rule ships with the `CronWorkflow`, and the first run is started by hand ([Start a run by hand](#fixes)) rather than left to the 02:00 schedule.

## Symptoms

`OnlineEvalStale` in `#rl-mlops`. On the `Online evaluation` dashboard in Grafana, the newest point is more than a day old, or the panels show no data. The MLflow experiment `post-summarizer-online-evaluation` has no run for the last day or more.

## Impact

A blind spot, not an outage: **SEV3** (in [`incident-response.md`](incident-response.md)). Readers see no change. It matters more while a canary or a new prompt version is out, since its quality is then unmeasured.

## Checks

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **The schedule and the controller:**

    ```bash
    kubectl -n online-eval get cronworkflows
    kubectl -n argo-workflows get pods
    ```

    **Expected:** `online-eval-daily` listed with a recent `LAST SCHEDULED` time (02:00 New York time) and not suspended; the controller's pod `Running` and ready. A missing `CronWorkflow` or a controller that is not ready points to Likely causes 1 and 2. Right after the first deployment, no run has happened yet: start the first run by hand (Fixes).

2. **The recent runs:**

    ```bash
    kubectl -n online-eval get workflows --sort-by=.metadata.creationTimestamp
    ```

    **Expected:** one workflow a day, the newest `Succeeded`. A `Failed` or `Error` run names the step that stopped it in Check 3; no run at all for the last day points back to Check 1.

3. **The failed step's logs:** with the newest failed workflow's name from Check 2 in place of `<workflow>`:

    ```bash
    kubectl -n online-eval get workflow <workflow> -o jsonpath='{range .status.nodes.*}{.displayName}{" "}{.phase}{" "}{.message}{"\n"}{end}'
    kubectl -n online-eval logs -l workflows.argoproj.io/workflow=<workflow> --all-containers --tail=50
    ```

    **Expected:** the four steps `sample`, `score`, `drift` and `log`, each `Succeeded`. A failed step's message and logs name the cause: a `401` or `403` from WordPress (its credential), from the gateway (the `online-eval` key or its budget) or from MLflow (the `online-eval` user); a timeout to one of them (the network policy, or the service down); an `OOMKilled` pod (the limits).

4. **The figures in Prometheus:** in Grafana, **Explore**, data source **Prometheus**, run `time() - summarizer_online_eval_last_success_timestamp_seconds`.

    **Expected:** a value under 86400 (a day) once a run has succeeded. No series while Check 2 shows a recent `Succeeded` run means the figures do not reach Prometheus: the Pushgateway or the exporter that serves them, or its scrape target.

## Likely causes

1. The `CronWorkflow` suspended (by hand, for a test) or removed, or the controller down.
2. A step failing on a credential: the WordPress application password, the gateway key or the MLflow user rotated without the `ExternalSecret`'s value following, or the key's budget spent.
3. A dependency down or unreachable: the gateway, MLflow or WordPress, or a network-policy change.
4. The workflow pod killed for memory, or `rl-onprem-cp03` short of memory so the pod stays `Pending`.
5. The run succeeded but the figures did not reach Prometheus (Check 4).
6. The rule newly deployed and no run started by hand yet.

## Fixes

- **Suspended schedule** (risk low, reversible, Git): the `CronWorkflow`'s `suspend` comes from Git; set it back to `false` (or remove it) in a pull request, then start a run by hand (next fix).

    **Expected:** once Argo CD has applied the change, Check 1 shows `online-eval-daily` not suspended.

- **Start a run by hand** (risk low, reversible, command), after the cause is fixed, and once right after the first deployment:

    ```bash
    argo submit -n online-eval --from cronwf/online-eval-daily
    ```

    Pending the operator, decision 12 of the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-2/4.6-online-evaluation-and-drift/) ([russetleaf-docs pull request #1141](https://github.com/russetleaf/russetleaf-docs/pull/1141) until it merges): the `argo` CLI, which uses the operator's kubeconfig, is not installed. The recommended option B replaces this command with a `kubectl create` of a `Workflow` built from the `CronWorkflow`'s `workflowSpec`; option A pins the CLI in this repository's `.mise.toml`. The verifier checks the command before the runbook is rehearsed. Record the run in the incident thread.

    **Expected:** a new workflow in Check 2 that ends `Succeeded`, and Check 4's value under 86400; the alert resolves.

- **A credential** (risk low, reversible, follows its own procedure): rotate or restore it with the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/)'s steps for that credential, never by editing the `Secret` by hand, then start a run by hand.

    **Expected:** Check 3's next run shows no `401` or `403`, and the run ends `Succeeded`.

- **A dependency down** (risk low, reversible): follow that component's own alert and runbook (the gateway's, MLflow's or WordPress's); then start a run by hand.

    **Expected:** as for a run by hand.

- **Memory** (risk medium, reversible, Git): raise the workflow's memory limit within `rl-onprem-cp03`'s margin in the [memory budget](https://docs.russetleaf.dev/phase-2-ai-mlops/design/#memory-budget); if it does not fit, bring the question to the operator.

    **Expected:** the next run has no `OOMKilled` pod and ends `Succeeded`.

- **A bad change** (risk low, reversible, Git): revert it.

    **Expected:** once Argo CD has applied the revert, a run by hand ends `Succeeded`.

## Escalation

None while the summarizer works. If the evaluation stays stale through a canary or a prompt change, hold the rollout (step 4.9) until the figures are back, and say so in `#rl-mlops`.

## Related

The `Online evaluation` dashboard in Grafana; the MLflow experiment `post-summarizer-online-evaluation`; `SummaryQualityDegraded.md` and [`InputDriftDetected.md`](InputDriftDetected.md); the [Phase 2 step 4.6 spec](https://docs.russetleaf.dev/specs/phase-2/4.6-online-evaluation-and-drift/).
