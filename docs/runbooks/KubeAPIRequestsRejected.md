# Runbook: KubeAPIRequestsRejected

- **Alert:** `KubeAPIRequestsRejected`
- **Severity:** warning
- **Components:** The Kubernetes API server
- **Related decisions:** [ADR 1034](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1034-kubernetes-threat-model-coverage/)

## Summary

API Priority and Fairness has been rejecting requests at a priority level for 10 minutes: a client is flooding the API server, or a level is too small.

## Symptoms

`KubeAPIRequestsRejected` in `#rl-onprem-alerts`, naming the priority level; slow `kubectl`, controllers falling behind.

## Impact

Controllers and the operator's commands are slowed or refused: **SEV3**, or SEV2 if Argo CD or cert-manager cannot work.

## Checks

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **Which level and which flow schema:**

    ```bash
    kubectl get --raw /metrics | grep apiserver_flowcontrol_rejected_requests_total | grep -v ' 0$'
    kubectl get flowschemas
    ```

    The counters belong to whichever API server answers the request; run it a few times, since each control-plane node has its own.
2. **Who sends the requests:** the API server's audit log on each control-plane node (10.10.0.11, 10.10.0.12 and 10.10.0.13; each logs only its own API server), through Talos: `talosctl -n <node address> -e <node address> ls /var/log/audit/kube` to see the file, then `talosctl -n <node address> -e <node address> read /var/log/audit/kube/kube-apiserver.log | tail -50`, looking for one user or service account with many requests.

    **Expected:** the `ls` lists `kube-apiserver.log` (with older, rotated files beside it); the `read` prints the last 50 audit events, one JSON object a line. A `user.username` in most of them (a service account such as `system:serviceaccount:<namespace>:<name>`, or a person) is the client flooding the API server; requests spread over many users point to a priority level that is too small.

## Likely causes

- A controller in a loop (a bad deployment, a misbehaving operator).
- A script or tool polling the API too often.
- A deliberate flood (a security signal).

## Fixes

- **A misbehaving workload** (risk low, reversible, Git or command): scale it down (`kubectl -n <namespace> scale deployment <name> --replicas=0`) or revert its change.

    **Expected:** `deployment.apps/<name> scaled`, or the revert applied by Argo CD; within minutes, Check 1's rejected counters stop rising, and the alert resolves.

- **Unexplained:** treat as a security signal ([`incident-response.md`](incident-response.md)).

    **Expected:** the incident declared, with the audit log's lines for the client recorded in its thread.

## Escalation

If Argo CD or cert-manager are starved, declare a SEV2.

## Related

Grafana's **Kubernetes / API server** dashboard.
