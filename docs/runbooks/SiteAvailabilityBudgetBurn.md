# Runbook: SiteAvailabilityBudgetBurn

- **Alert:** `SiteAvailabilityBudgetBurn` (two alerts with one name: the page, `sloth_severity="page"`, and the ticket, `sloth_severity="ticket"`)
- **Severity:** critical (page) | warning (ticket)
- **Components:** WordPress (`wordpress` namespace), the gateway `ingress-public`, Cilium's Envoy, the database and the cache behind WordPress
- **Related decisions:** [ADR 1021](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1021-slos-and-error-budgets/), [ADR 1023](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1023-reliability-practice/)

## Summary

The site's availability SLO (99.5% of requests answered without a 5xx error at the gateway, over 28 days) is spending its error budget faster than it can afford. The page fires when 2% of the 28-day budget goes in 1 hour or 5% in 6 hours; the ticket when 10% goes in 1 day or in 3 days. Sloth generates the alert from [`platform/sloth/specs/site.yaml`](../../platform/sloth/specs/site.yaml).

## Symptoms

The page in `#rl-critical`, or the ticket in `#rl-onprem-alerts`; visitors see error pages (502, 503 or 500) for some or all requests. If the whole site is down, `SiteDown` usually fires as well.

## Impact

The page: visitors get errors now, at a rate that empties the budget within days: **SEV2**, or **SEV1** if `SiteDown` fires too ([`incident-response.md`](incident-response.md)). The ticket: a slow, steady error rate: **SEV3**. While the budget is exhausted, the `error-budget` check blocks production promotions other than those labeled `fix` or `reliability` (PENDING step 8.1 decision 3: whether the label lets a promotion through, and who may add it).

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. The queries run in Grafana's **Explore** with the `Prometheus` data source, or at `http://localhost:9090` after `kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 9090:9090`.

1. **Which alert fired:** the `sloth_severity` label says page or ticket; the page means a fast burn, so start the checks at once.
2. **The error ratio now and over the windows:**

    ```promql
    slo:sli_error:ratio_rate5m{sloth_id="site-availability"}
    slo:sli_error:ratio_rate1h{sloth_id="site-availability"}
    ```

    The ratio of 5xx responses; the 99.5% objective's budget is 0.005. A 5-minute ratio back near zero while the 1-hour one is high means the errors have stopped.
3. **Which responses fail:**

    ```promql
    sum by (envoy_response_code_class) (rate(envoy_cluster_upstream_rq_xx{envoy_cluster_name="wordpress:wordpress:80"}[5m]))
    ```

    Mostly class `5` from 503 with no traffic reaching the pods means no ready endpoint; 500 or 502 means WordPress or PHP fails.
4. **WordPress's pods:**

    ```bash
    kubectl -n wordpress get pods -o wide
    kubectl -n wordpress get endpointslices
    ```

    Pods `Running` and ready; the EndpointSlices list ready addresses.
5. **The database and the cache:** `MariaDBDown`, `MariaDBConnectionsNearLimit` or `ValkeyDown` firing at the same time point to the cause.
6. **What changed:** the latest promotions and syncs in `#rl-deploys`, and `argocd app list --core` (with `kubectl config set-context --current --namespace=argocd` set once) for applications not `Synced` and `Healthy`.

## Likely causes

- A recent WordPress release, plugin or configuration change that fails some requests.
- WordPress's pods not ready (crashes, failed probes, a node lost), so Envoy answers 503.
- The database or the cache down or saturated.

## Fixes

- **A recent release caused it** (risk low, reversible, Git): revert the production promotion's pull request; Argo CD applies the previous release within minutes. The revert is a `fix` and passes the `error-budget` check (PENDING step 8.1 decision 3).
- **Pods stuck after a node problem** (risk low, reversible, command): `kubectl -n wordpress rollout restart deployment/wordpress`, then check 4; record the command in the incident thread.
- **The database or the cache** (risk as in its runbook): follow [`MariaDBDown.md`](MariaDBDown.md), [`MariaDBConnectionsNearLimit.md`](MariaDBConnectionsNearLimit.md) or [`ValkeyDown.md`](ValkeyDown.md).
- **An external incident burned the budget** (risk low, Git): once the incident record exists, add its window to [`docs/slos/exclusions.yaml`](../slos/exclusions.yaml) in a pull request, so the `error-budget` check leaves it out.

## Escalation

The page: declare a SEV2 incident at once (SEV1 with `SiteDown`). A single incident that spends more than 20% of the 28-day budget gets a postmortem, as the error-budget policy says.

## Related

[`SiteAvailabilityBudgetExhausted.md`](SiteAvailabilityBudgetExhausted.md), [`SiteDown.md`](SiteDown.md), [`SiteLatencyBudgetBurn.md`](SiteLatencyBudgetBurn.md); `tools/error_budget.py` for the budget left over 28 days.
