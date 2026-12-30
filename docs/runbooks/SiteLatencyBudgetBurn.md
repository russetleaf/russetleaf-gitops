# Runbook: SiteLatencyBudgetBurn

- **Alert:** `SiteLatencyBudgetBurn` (two alerts with one name: the page, `sloth_severity="page"`, and the ticket, `sloth_severity="ticket"`)
- **Severity:** critical (page) | warning (ticket)
- **Components:** WordPress (`wordpress` namespace), the database and the cache behind it, the gateway `ingress-public`
- **Related decisions:** [ADR 1021](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1021-slos-and-error-budgets/), [ADR 1023](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1023-reliability-practice/)

## Summary

The site's latency SLO (95% of requests served by WordPress in under 1 second, over 28 days) is spending its error budget faster than it can afford. The page fires when 2% of the 28-day budget goes in 1 hour or 5% in 6 hours; the ticket when 10% goes in 1 day or in 3 days. The SLI reads Envoy's per-upstream histogram, which has no path, so every request WordPress serves counts, the administration pages and the REST API with the pages (the step 8.1 spec's decision 4, pending the operator; the SLI follows its recommendation A).

## Symptoms

The page in `#rl-critical`, or the ticket in `#rl-onprem-alerts`; pages load slowly. `MariaDBSlowQueriesRising` or `ValkeyDown` often fire too.

## Impact

The page: a large share of requests take over a second now: **SEV2**. The ticket: a steady share of slow requests: **SEV3** ([`incident-response.md`](incident-response.md)). While the budget is exhausted, the `error-budget` check blocks production promotions other than those labeled `fix` or `reliability` (PENDING step 8.1 decision 3: whether the label lets a promotion through, and who may add it).

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. The queries run in Grafana's **Explore** with the `Prometheus` data source, or at `http://localhost:9090` after `kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 9090:9090`.

1. **The share of slow requests:**

    ```promql
    slo:sli_error:ratio_rate5m{sloth_id="site-latency"}
    slo:sli_error:ratio_rate1h{sloth_id="site-latency"}
    ```

    The share over 1 second; the 95% objective's budget is 0.05.
2. **How slow, as the median and the 95 per cent quantile (milliseconds):**

    ```promql
    histogram_quantile(0.5, sum by (le) (rate(envoy_cluster_upstream_rq_time_bucket{envoy_cluster_name="wordpress:wordpress:80"}[5m])))
    histogram_quantile(0.95, sum by (le) (rate(envoy_cluster_upstream_rq_time_bucket{envoy_cluster_name="wordpress:wordpress:80"}[5m])))
    ```

    A high median means every request is slow (the database, the cache, CPU); a normal median with a high 95 per cent quantile means some pages or the administration and REST requests are slow.
3. **The pods' CPU and throttling:** Grafana's **Kubernetes / Compute Resources / Namespace (Pods)** dashboard for `wordpress`; pods at their CPU limit, or throttled, serve slowly.
4. **The database and the cache:** `MariaDBSlowQueriesRising`, `MariaDBConnectionsNearLimit` or `ValkeyDown`, and their runbooks' checks.
5. **What changed:** the latest promotions and syncs in `#rl-deploys`.

## Likely causes

- A plugin or theme update with a slow query or a slow outside call.
- The object cache down, so every request queries the database.
- WordPress's pods short of CPU (limits, or a node under load).

## Fixes

- **A recent release caused it** (risk low, reversible, Git): revert the production promotion's pull request; the revert is a `fix` and passes the `error-budget` check (PENDING step 8.1 decision 3).
- **The cache or the database** (risk as in its runbook): follow [`ValkeyDown.md`](ValkeyDown.md) or [`MariaDBSlowQueriesRising.md`](MariaDBSlowQueriesRising.md).
- **Pods short of CPU** (risk low, reversible, Git): raise the WordPress pods' CPU request and limit, or their replicas, in a pull request.

## Escalation

The page: declare a SEV2 incident at once. A single incident that spends more than 20% of the 28-day budget gets a postmortem, as the error-budget policy says.

## Related

[`SiteLatencyBudgetExhausted.md`](SiteLatencyBudgetExhausted.md), [`SiteAvailabilityBudgetBurn.md`](SiteAvailabilityBudgetBurn.md), [`MariaDBSlowQueriesRising.md`](MariaDBSlowQueriesRising.md).
