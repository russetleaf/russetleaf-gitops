# Runbook: NamespaceDailyCostSpike

- **Alert:** `NamespaceDailyCostSpike`
- **Severity:** warning
- **Components:** OpenCost (the `Deployment` `opencost` in `opencost`), its metrics in Prometheus, the recording rule `namespace:opencost_hourly_cost:sum`
- **Related decisions:** [ADR 1012](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1012-opencost-and-aws-billing/), [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/)

## Summary

A namespace's estimated cost over the last 24 hours is more than twice its daily average over the 7 days before, and more than 5% of the whole cluster's running cost, for an hour. OpenCost prices what a namespace has allocated (its CPU and memory requests, or its use where that is higher), so the alert means the namespace asks for much more of the cluster than it did last week. The cost itself is small (the cluster runs on a few dollars of electricity a month); the alert matters because it shows a workload that grew, scaled out or is stuck in a loop.

## Symptoms

`NamespaceDailyCostSpike` in `#rl-costs`, naming the namespace. On the OpenCost dashboard (`rl-opencost`), the namespace's band in "Cost per namespace" widens, and its line in "Last 24 hours against the 7 days before" is above 2.

## Impact

None directly: **SEV3** at most. A namespace that asks for more CPU or memory than before can crowd out other workloads on its node; if pods are also pending or evicted, follow the alerts for those instead.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. Replace `<namespace>` with the namespace the alert names.

1. **What grew:** the dashboard `rl-opencost`, the namespace's cost over the last 7 days: a step (a change was deployed) or a steady climb (scaling, a leak).
2. **The namespace's pods and their requests:**

    ```bash
    kubectl -n <namespace> get pods -o wide
    kubectl -n <namespace> get pods -o custom-columns='NAME:.metadata.name,CPU:.spec.containers[*].resources.requests.cpu,MEMORY:.spec.containers[*].resources.requests.memory'
    kubectl -n <namespace> top pods
    ```

    Look for more replicas than usual, a raised request, or a pod using far more than it requests.

3. **Recent changes:** in Argo CD, the namespace's Application's history (`argocd app history <application>`), and the merged pull requests to `russetleaf-gitops` in the last two days.
4. **OpenCost's own figures,** to compare with the alert:

    ```bash
    kubectl -n opencost port-forward deployment/opencost 9003 &
    curl -s 'http://localhost:9003/allocation?window=1d&aggregate=namespace'
    kill %1
    ```

5. **The prices:** in Prometheus, `max(node_cpu_hourly_cost)` and `max(node_ram_hourly_cost)` equal the prices in `platform/opencost/overlays/onprem/values.yaml`. A price change raises every namespace at once, which the alert's comparison with the cluster's cost does not hide.

## Likely causes

- A deliberate change: more replicas, higher requests, a new workload in the namespace. Expected; the alert clears once the change is a week old.
- A job or pod restarting in a loop, or a CronJob whose runs overlap.
- A horizontal autoscaler stuck at its maximum.
- A change of the electricity prices in the values (every namespace rises together).

## Fixes

- **A deliberate change** (risk none): no action; note it in `#rl-costs`. The alert resolves as the 7-day baseline catches up, within a week.
- **A runaway workload** (risk low, Git): set the replicas or requests back in the namespace's values and merge the pull request; for a crash loop, fix its cause first.
- **Overlapping CronJob runs** (risk low, Git): set `concurrencyPolicy: Forbid` on the CronJob.
- **Wrong thresholds** (risk low, Git): after the first fortnight's data, adjust the factor (2) or the floor (5%) in `platform/opencost/base/rules/opencost.yaml`, with its test in `rules/tests/opencost.yaml`, and record the reason in the rule's comment.

## Escalation

None for cost alone. If the namespace's growth leaves pods pending or nodes short of memory, follow those alerts and, if the site is affected, declare an incident as [`incident-response.md`](incident-response.md) describes.

## Related

- The OpenCost dashboard (`rl-opencost`) in Grafana.
- `platform/opencost/README.md`: how the prices are derived, and how to reach OpenCost.
