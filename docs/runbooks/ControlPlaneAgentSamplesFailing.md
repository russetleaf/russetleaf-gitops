# Runbook: ControlPlaneAgentSamplesFailing

- **Alert:** `ControlPlaneAgentSamplesFailing`
- **Severity:** warning
- **Components:** the control-plane agent (`monitoring-control-plane-agent` in `monitoring-host`), Prometheus's remote-write receiver
- **Related decisions:** the [step 4.4 spec](https://docs.russetleaf.dev/specs/phase-1/4.4-monitoring/), decision 2 (etcd, the controller manager and the scheduler on loopback, CIS Kubernetes Benchmark 1.3.7 and 1.4.2)

## Summary

The Prometheus agent on a control-plane node has been failing to send some samples to Prometheus for 15 minutes, so part of that node's etcd, controller manager and scheduler metrics is lost. When nothing arrives at all, the chart's `KubeSchedulerDown` and `KubeControllerManagerDown` fire instead, and this alert goes quiet with the agent's own metrics.

## Symptoms

`ControlPlaneAgentSamplesFailing` in `#rl-onprem-alerts`, naming the node; gaps in the etcd, controller manager and scheduler dashboards for that node.

## Impact

Monitoring only: the control plane itself is unaffected. **SEV3**.

## Checks

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **The agent's log on that node:**

    ```bash
    kubectl -n monitoring-host get pods -l app.kubernetes.io/name=monitoring-control-plane-agent -o wide
    kubectl -n monitoring-host logs <pod on the node> --tail=50 | grep -E 'level=(WARN|ERROR)'
    ```

    **Expected:** one agent per control-plane node, then its warnings and errors. Two kinds of failure show differently, as Prometheus's remote-write code logs them (`storage/remote/queue_manager.go`):

    - `Failed to send batch, retrying` (level `WARN`) with `no route to host` or `connection refused`: Prometheus or its Service is not ready. The agent retries these.
    - `non-recoverable error` (level `ERROR`) with `server returned HTTP status 400 Bad Request`, often with `out of order sample`: Prometheus refused those samples. A 400 is not retried, so the samples are dropped.
2. **Prometheus:** `kubectl -n monitoring get pods prometheus-monitoring-kube-prometheus-prometheus-0` is `2/2` `Running`, and its arguments include `--web.enable-remote-write-receiver`:

    ```bash
    kubectl -n monitoring get pod prometheus-monitoring-kube-prometheus-prometheus-0 -o jsonpath='{.spec.containers[?(@.name=="prometheus")].args}' | tr ',' '\n' | grep remote-write
    ```

## Likely causes

- Prometheus restarting or out of resources (its own alerts, `PrometheusNotIngestingSamples` among them, usually fire too).
- A change to the agent's configuration or to Prometheus's values that turned off the receiver.

## Fixes

- **Prometheus unhealthy** (risk low, reversible, command): follow its own alerts; once it is ready, the agent resends what its write-ahead log still holds (a few hours).

    **Expected:** Check 2 shows Prometheus `2/2` `Running`; the agent's log shows no new `Failed to send batch` lines, and the alert resolves.

- **The receiver turned off** (risk low, reversible, Git): restore `prometheus.prometheusSpec.enableRemoteWriteReceiver: true` in `platform/monitoring/overlays/onprem/values.yaml`.

    **Expected:** once Argo CD has applied it and Prometheus has restarted, Check 2 prints `--web.enable-remote-write-receiver` and shows the pod `2/2` `Running`; the alert resolves.

- **One agent stuck** (risk low, reversible, command): `kubectl -n monitoring-host delete pod <pod>`; the DaemonSet starts it again. Then `kubectl -n monitoring-host rollout status daemonset/monitoring-control-plane-agent`.

    **Expected:** `pod "<pod>" deleted`; then `daemon set "monitoring-control-plane-agent" successfully rolled out`; the new pod `Running` with every container ready, and no new warnings or errors in Check 1.

## Escalation

None needed; if `KubeSchedulerDown` or `KubeControllerManagerDown` also fire, check the components themselves first (`kubectl -n kube-system get pods -l 'k8s-app in (kube-controller-manager,kube-scheduler)'`).

## Related

The chart's etcd, controller manager and scheduler dashboards in Grafana.
