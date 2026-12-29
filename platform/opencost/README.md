# `platform/opencost`: cost allocation on rl-onprem

OpenCost splits the on-premises cluster's cost by namespace and workload (Phase 1 [step 7.3](https://docs.russetleaf.dev/specs/phase-1/7.3-opencost/); [ADR 1012](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1012-opencost-and-aws-billing/)): the chart `opencost` 2.5.37 (`https://opencost.github.io/opencost-helm-chart`), OpenCost 1.122.0, one replica in the namespace `opencost` on `rl-onprem-cp03`. The Application `opencost` (wave 0) renders the chart with `overlays/onprem/values.yaml`.

## What is here

- `overlays/onprem/values.yaml`: the chart's values:
    - the existing Prometheus from step 4.4 (`monitoring-kube-prometheus-prometheus` in `monitoring`, port 9090), and the chart's `ServiceMonitor` for OpenCost's own metrics;
    - OpenCost's kube-state-metrics v1 metrics off, since step 4.4's kube-state-metrics already runs;
    - no persistence and the Collector DataSource off, so allocation comes from Prometheus's 15 days;
    - the on-premises prices (decision 1, option A: electricity only), with their derivation;
    - both containers as UID 1001 within the restricted Pod Security profile, images by digest, and the MCP server off.

## The prices

OpenCost's custom prices are cluster-wide: one price per vCPU-hour and one per GiB-hour for all three nodes. The values derive them from the nodes' electricity: the cluster's hourly cost (the three nodes' average draw times the rate per kWh) is split between CPU and RAM in the ratio of OpenCost's default prices, and divided by the cluster's 14 vCPUs and 32 GiB. The figures in the values are provisional (15 W per node and USD 0.15 per kWh, both assumed) until the operator's readings replace them; the derivation is recorded in [ADR 1012](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1012-opencost-and-aws-billing/) once they do.

The units are inferred from the metric names `node_cpu_hourly_cost` and `node_ram_hourly_cost`, since no OpenCost page documents them; after the first sync, both metrics are compared with the configured prices.

## Reaching OpenCost

There is no hostname. The API and the UI are reached through a port-forward:

```bash
kubectl -n opencost port-forward deployment/opencost 9003 9090
curl -s 'http://localhost:9003/allocation?window=1d&aggregate=namespace'
```

The UI is then at `http://localhost:9090`.

## Not yet here

- The weekly summary in `#rl-costs` (decision 2), pending the operator's decision.
- The `PrometheusRule` `opencost` with `NamespaceDailyCostSpike`, its `promtool` test and its runbook, and the Grafana dashboard, later in step 7.3.
