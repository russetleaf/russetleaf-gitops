# Runbook: HubbleDNSErrors

- **Alert:** `HubbleDNSErrors`
- **Severity:** warning
- **Components:** CoreDNS, Cilium, Hubble, the router
- **Related decisions:** [ADR 1027](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1027-cilium-cni/)

## Summary

More than a tenth of the cluster's DNS answers have been server failures or refusals for 15 minutes. CoreDNS, or its upstream, is failing: CoreDNS forwards to Talos's host DNS on each node (`169.254.116.108`), which forwards to the router, `10.10.0.1`.

Hubble sees DNS answers only for traffic through Cilium's DNS proxy, which the cluster-wide network policy of Phase 1 step 6.3 turns on; before that step, the `hubble_dns_*` metrics are absent and this alert cannot fire.

## Symptoms

`HubbleDNSErrors` in `#rl-onprem-alerts`; workloads failing to resolve names outside the cluster.

## Impact

Outbound connections by name fail: **SEV2** if the site depends on them, otherwise SEV3.

## Checks

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **Which answers fail:**

    ```bash
    for p in $(kubectl -n kube-system get pods -l k8s-app=cilium -o name); do kubectl -n kube-system exec "$p" -c cilium-agent -- hubble observe --protocol dns --last 200; done | grep -E 'RCode: (Server Failure|Query Refused)'
    ```

    Each agent sees only its own node's flows, so the loop asks every agent. Hubble prints an `RCode` only for an error answer (`DNS Answer RCode: Server Failure ...`); the lines name the pods that got them.

2. **CoreDNS:** `kubectl -n kube-system get pods -l k8s-app=kube-dns` and `kubectl -n kube-system logs -l k8s-app=kube-dns --tail=30`.
3. **The upstream:** from the workstation, `dig @10.10.0.1 russetleaf.dev`; a failure points at the router or the ISP.

## Likely causes

- The router's DNS or the internet provider's resolvers failing.
- CoreDNS pods down or overloaded.

## Fixes

- **CoreDNS unhealthy** (risk low, reversible, command): `kubectl -n kube-system rollout restart deployment/coredns`, then `kubectl -n kube-system rollout status deployment/coredns`.

    **Expected:** `deployment.apps/coredns restarted`; then `deployment "coredns" successfully rolled out`; Check 2 shows every CoreDNS pod `Running` and `1/1`, and Check 1 no new error answers.

- **The upstream failing:** check the router's WAN and DNS settings (`rl-onprem-rt01`), and the status page of the internet provider.

    **Expected:** once fixed, Check 3's `dig` shows `status: NOERROR` with an answer, and Check 1 no new error answers.

## Escalation

If the site is affected, follow [`SiteDown.md`](SiteDown.md).

## Related

Grafana's **Hubble / DNS Overview (Namespace)** dashboard.
