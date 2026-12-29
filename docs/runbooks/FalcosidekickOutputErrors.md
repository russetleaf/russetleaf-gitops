# Runbook: FalcosidekickOutputErrors

- **Alert:** `FalcosidekickOutputErrors`
- **Severity:** warning
- **Components:** Falcosidekick (the Deployment `falco-falcosidekick` in `falco`), its outputs: Alertmanager (`monitoring-kube-prometheus-alertmanager` in `monitoring`) and Loki's `security` tenant (`logging-loki` in `logging`)
- **Related decisions:** [ADR 1015](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1015-process-allow-listing/), [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/)

## Summary

Falcosidekick has failed to send Falco events to one output for 5 minutes: its counter `falcosecurity_falcosidekick_outputs_total` with `status="error"` is rising for the `destination` the alert names, `alertmanager` or `loki` (Falcosidekick 2.35.1 counts each failed send there, `outputs/alertmanager.go` and `outputs/loki.go`). Events whose send failed have not reached that output.

## Symptoms

`FalcosidekickOutputErrors` in `#rl-security`, naming the destination. With `alertmanager`, Falco's alerts stop reaching `#rl-security`; with `loki`, Falco's events stop arriving in the `security` tenant and its Grafana panel.

## Impact

- **`alertmanager`:** security alerts from Falco are not delivered: **SEV2**. Falco still logs every event to its own output, so the pods' logs keep them while it lasts.
- **`loki`:** alerts still arrive, but the 90-day record of events has a gap ([ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/)): **SEV3**.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

1. **Falcosidekick's log:** each failed send logs the output and the error (`connection refused`, `no such host`, a `4xx` or `5xx` status):

    ```bash
    kubectl -n falco get pods -l app.kubernetes.io/name=falcosidekick
    kubectl -n falco logs deployment/falco-falcosidekick --tail=50 | grep -i -E 'alertmanager|loki|error'
    ```

2. **Which outputs fail, from Prometheus:** a positive value per failing destination:

    ```bash
    kubectl get --raw '/api/v1/namespaces/monitoring/services/monitoring-kube-prometheus-prometheus:http-web/proxy/api/v1/query?query=sum%20by%20(destination,status)%20(increase(falcosecurity_falcosidekick_outputs_total%7Bnamespace%3D%22falco%22%7D%5B10m%5D))' \
      | jq -r '.data.result[] | "\(.metric.destination) \(.metric.status) \(.value[1])"'
    ```

3. **The destination itself:** for `alertmanager`, `kubectl -n monitoring get pods -l app.kubernetes.io/name=alertmanager`; for `loki`, `kubectl -n logging get pods` and Loki's own alerts.
4. **The network path:** a Hubble drop between `falco` and the destination's namespace means a network policy refuses it (step 6.3):

    ```bash
    kubectl -n kube-system exec ds/cilium -c cilium-agent -- hubble observe --namespace falco --verdict DROPPED --last 20
    ```

5. **A recent change:** `git -C ~/GitHub/russetleaf-gitops log --oneline -5 -- platform/falco platform/monitoring platform/logging`.

## Likely causes

- The destination is down or restarting (Alertmanager, or Loki during an upgrade).
- A network policy that does not allow `falco` to reach it.
- An address or tenant changed in `platform/falco/overlays/onprem/values.yaml`, or a destination's Service renamed.
- Loki refusing the push: a rate limit, or the `security` tenant's limits.

## Fixes

- **Destination down** (risk low, command or Git): fix the destination by its own runbook; Falcosidekick resumes on the next event.
- **Network policy** (risk low, reversible, Git): add the missing egress from `falco` and ingress at the destination, in step 6.3's policies.
- **Wrong address or tenant** (risk low, reversible, Git): correct `falcosidekick.config.alertmanager.hostport` or `falcosidekick.config.loki` in the values.
- **Events lost while it lasted:** read them from Falco's own log for the period, `kubectl -n falco logs <falco pod> -c falco --since=<duration>`, and record in the incident thread which alerts were missed.

## Escalation

If Falco's alerts cannot reach Alertmanager for more than an hour, watch Falco's log by hand meanwhile and declare **SEV2** in `incident-response.md`.

## Related

[`FalcoNotRunning.md`](FalcoNotRunning.md), [`FalcoEventsDropped.md`](FalcoEventsDropped.md), [`platform/falco/README.md`](../../platform/falco/README.md).
