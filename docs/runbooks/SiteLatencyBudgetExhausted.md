# Runbook: SiteLatencyBudgetExhausted

- **Alert:** `SiteLatencyBudgetExhausted`
- **Severity:** notice (`team="deploys"`, posted to `#rl-deploys` when it starts firing and again every 24 hours while it fires, the route's `repeat_interval`, with no resolved notice)
- **Components:** the site's latency SLO, the `error-budget` check on production pull requests
- **Related decisions:** [ADR 1021](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1021-slos-and-error-budgets/)

## Summary

Sloth's recorded series show the site's latency budget (95% of requests under 1 second over 28 days) at or below zero. The alert is informational: it reads `slo:period_error_budget_remaining:ratio`, which ignores [`docs/slos/exclusions.yaml`](../slos/exclusions.yaml) and covers only the data recorded since the rules were created, while the `error-budget` check computes the budget from the raw counters with the exclusions. The check decides whether a promotion may ship.

## Symptoms

A message in `#rl-deploys`, repeated every 24 hours while the budget stays exhausted; usually `SiteLatencyBudgetBurn` fired before it. The next production promotion's `error-budget` check fails unless the budget has recovered or the pull request is labeled `fix` or `reliability` (PENDING step 8.1 decision 3: whether the label lets a promotion through, and who may add it).

## Impact

No outage of its own: the budget for the last 28 days is spent, so the error-budget policy halts promotions other than fixes until it recovers. Not an incident by itself.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **The budget the check reads:** forward Prometheus in its own terminal, then run the tool from a clone of this repository:

    ```bash
    kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 9090:9090
    ```

    ```bash
    python3 tools/error_budget.py --prometheus-url http://localhost:9090
    ```

    The line `site-latency` shows the budget left and `exhausted` or `ok`; exit status 1 means a budget is exhausted.
2. **Whether the slowness has stopped:** `slo:sli_error:ratio_rate1h{sloth_id="site-latency"}` well under 0.05 in Grafana's **Explore**.
3. **Which requests were slow:** the checks of [`SiteLatencyBudgetBurn.md`](SiteLatencyBudgetBurn.md); the SLI counts every request WordPress serves, the administration pages and the REST API with the pages.

## Likely causes

- One or more slow periods in the last 28 days that `SiteLatencyBudgetBurn` reported.
- A steady share of slow requests under the ticket's threshold, such as a slow administration page used often.

## Fixes

- **The slowness continues** (risk as in its runbook): follow [`SiteLatencyBudgetBurn.md`](SiteLatencyBudgetBurn.md).
- **An external incident spent it** (risk low, Git): add its window to [`docs/slos/exclusions.yaml`](../slos/exclusions.yaml) in a pull request, with the link to the incident record.
- **A fix must ship meanwhile** (risk low, reversible): label the production pull request `fix` or `reliability`; the check then passes, and the label records the decision. PENDING step 8.1 decision 3: whether the label lets a promotion through, and who may add it.
- **Otherwise** wait: the budget recovers as the slow days leave the 28-day window, and the check shows the recovery.

## Escalation

A single incident that spent more than 20% of the budget gets a postmortem, as the error-budget policy says. Disagreements over the policy are decided by the operator.

## Related

[`SiteLatencyBudgetBurn.md`](SiteLatencyBudgetBurn.md), [`SiteAvailabilityBudgetExhausted.md`](SiteAvailabilityBudgetExhausted.md).
