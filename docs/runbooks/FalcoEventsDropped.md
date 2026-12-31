# Runbook: FalcoEventsDropped

- **Alert:** `FalcoEventsDropped`
- **Severity:** warning
- **Components:** Falco (the DaemonSet `falco` in `falco`), the modern eBPF probe's ring buffers
- **Related decisions:** [ADR 1015](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1015-process-allow-listing/), [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/)

## Summary

Falco on one node has dropped kernel events for 5 minutes: its counter `falcosecurity_scap_n_drops_total` is rising. The probe writes events to a ring buffer shared with Falco; when Falco reads more slowly than the kernel writes, the buffer fills and new events are lost before any rule sees them.

## Symptoms

`FalcoEventsDropped` in `#rl-security`, naming the Falco pod. Falco may also send its own event about the drops (`Falco internal: syscall event drop`, from `syscall_event_drops` in its configuration), which reaches `#rl-security` through Falcosidekick.

## Impact

Rules may miss what happened on that node while events are dropped; detection is partial rather than blind: **SEV3**. Drops that start together with other security alerts may be an attempt to flood Falco: **SEV2**.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **The pod, its node and its use:**

    ```bash
    kubectl -n falco get pods -l app.kubernetes.io/name=falco -o wide
    kubectl -n falco top pod <pod> --containers
    kubectl top node <node>
    ```

2. **Falco's log about the drops:**

    ```bash
    kubectl -n falco logs <pod> -c falco --since=30m | grep -i -E 'drop|buffer'
    ```

3. **The drop rate and the event rate, from Prometheus:** drops per second on that pod, then the events Falco read per second:

    ```bash
    kubectl get --raw '/api/v1/namespaces/monitoring/services/monitoring-kube-prometheus-prometheus:http-web/proxy/api/v1/query?query=sum%20by%20(pod)%20(rate(falcosecurity_scap_n_drops_total%7Bnamespace%3D%22falco%22%7D%5B10m%5D))' \
      | jq -r '.data.result[] | "\(.metric.pod) \(.value[1])"'
    kubectl get --raw '/api/v1/namespaces/monitoring/services/monitoring-kube-prometheus-prometheus:http-web/proxy/api/v1/query?query=sum%20by%20(pod)%20(rate(falcosecurity_scap_n_evts_total%7Bnamespace%3D%22falco%22%7D%5B10m%5D))' \
      | jq -r '.data.result[] | "\(.metric.pod) \(.value[1])"'
    ```

4. **What is busy on the node:** a burst of system calls (a backup, an image pull, a load test in staging, step 7.12) explains a short spell of drops; drops without one are looked at in the pods running on that node, `kubectl get pods -A -o wide --field-selector spec.nodeName=<node>`.

## Likely causes

- A burst of system calls on the node, larger than the ring buffer absorbs.
- Falco short of CPU on a busy node (it has a CPU request and no limit, [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/), so it competes only by its request).
- A rule that is expensive to evaluate, added recently.
- Deliberate load meant to hide activity.

## Fixes

- **Short burst with a known cause** (no change): note it in the incident thread; the alert resolves once the counter stops rising.
- **Repeated drops** (risk low, reversible, Git): raise the buffer, `driver.modernEbpf.bufSizePreset` in `platform/falco/overlays/onprem/values.yaml` (4 by default; each step up doubles the memory per buffer), or Falco's CPU request; record the measured event rate with the change (step 7.1 spec, "Risks and rollback").
- **An expensive rule** (risk low, reversible, Git): narrow it, or revert the change that added it.

## Escalation

Drops that persist after a buffer change, or that come with signs of an intrusion, go to `incident-response.md` as SEV2.

## Related

[`FalcoNotRunning.md`](FalcoNotRunning.md), [`FalcosidekickOutputErrors.md`](FalcosidekickOutputErrors.md), [`platform/falco/README.md`](../../platform/falco/README.md).
