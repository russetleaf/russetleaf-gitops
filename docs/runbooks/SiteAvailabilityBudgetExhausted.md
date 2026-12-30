# Runbook: SiteAvailabilityBudgetExhausted

- **Alert:** `SiteAvailabilityBudgetExhausted`
- **Severity:** notice (`team="deploys"`, posted to `#rl-deploys` when it starts firing and again every 24 hours while it fires, the route's `repeat_interval`, with no resolved notice)
- **Components:** the site's availability SLO, the `error-budget` check on production pull requests
- **Related decisions:** [ADR 1021](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1021-slos-and-error-budgets/)

## Summary

Sloth's recorded series show the site's availability budget (99.5% over 28 days) at or below zero. The alert is informational: it reads `slo:period_error_budget_remaining:ratio`, which ignores [`docs/slos/exclusions.yaml`](../slos/exclusions.yaml) and covers only the data recorded since the rules were created, while the `error-budget` check computes the budget from the raw counters with the exclusions. The check decides whether a promotion may ship.

## Symptoms

A message in `#rl-deploys`, repeated every 24 hours while the budget stays exhausted; usually `SiteAvailabilityBudgetBurn` fired before it. The next production promotion's `error-budget` check fails unless the budget has recovered or the pull request is labeled `fix` or `reliability` (PENDING step 8.1 decision 3: whether the label lets a promotion through, and who may add it).

## Impact

No outage of its own: the budget for the last 28 days is spent, so the error-budget policy halts promotions other than fixes until it recovers. Not an incident by itself; the burn that spent it may have been one.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **The budget the check reads:** forward Prometheus in its own terminal, then run the tool from a clone of this repository:

    ```bash
    kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 9090:9090
    ```

    ```bash
    python3 tools/error_budget.py --prometheus-url http://localhost:9090
    ```

    The line `site-availability` shows the budget left and `exhausted` or `ok`; exit status 1 means a budget is exhausted.
2. **Whether the errors were external:** the incident records of the last 28 days ([`incident-response.md`](incident-response.md)); an outage outside the cluster's control (an ISP, a supplier) may be excluded.
3. **Whether the burn has stopped:** `slo:sli_error:ratio_rate1h{sloth_id="site-availability"}` near zero in Grafana's **Explore**.

## Likely causes

- One or more incidents in the last 28 days that `SiteAvailabilityBudgetBurn` reported.
- A long, slow error rate under the ticket's threshold.

## Fixes

- **The burn continues** (risk as in its runbook): follow [`SiteAvailabilityBudgetBurn.md`](SiteAvailabilityBudgetBurn.md).
- **An external incident spent it** (risk low, Git): add its window to [`docs/slos/exclusions.yaml`](../slos/exclusions.yaml) in a pull request, with the link to the incident record.
- **A fix must ship meanwhile** (risk low, reversible): label the production pull request `fix` or `reliability`; the check then passes, and the label records the decision. PENDING step 8.1 decision 3: whether the label lets a promotion through, and who may add it.
- **Otherwise** wait: the budget recovers as the bad days leave the 28-day window, and the check shows the recovery (this channel gets no resolved notice).

## Escalation

A single incident that spent more than 20% of the budget gets a postmortem, as the error-budget policy says. Disagreements over the policy are decided by the operator.

## Related

[`SiteAvailabilityBudgetBurn.md`](SiteAvailabilityBudgetBurn.md), [`SiteLatencyBudgetExhausted.md`](SiteLatencyBudgetExhausted.md).
