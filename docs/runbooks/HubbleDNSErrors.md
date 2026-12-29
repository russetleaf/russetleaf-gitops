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

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig; `argocd ... --core` needs the context's namespace set once: `kubectl config set-context --current --namespace=argocd`.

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

- **CoreDNS unhealthy** (risk low, reversible, command): `kubectl -n kube-system rollout restart deployment/coredns`, as a member of `russetleaf-platform-admin@russetleaf.dev`: CoreDNS is Talos's, not an Argo CD Application, so Argo CD's restart action does not reach it, and the `operator` role may not patch Deployments (step 4.7, decision 16A). This changes once [pull request #64](https://github.com/russetleaf/russetleaf-gitops/pull/64) merges and CoreDNS is the Argo CD Application `coredns`: then the `operator` role restarts it through Argo CD's restart action (`argocd app actions run coredns restart --kind Deployment --resource-name coredns --namespace kube-system`), and this line is updated in that change.
- **The upstream failing:** check the router's WAN and DNS settings (`rl-onprem-rt01`), and the status page of the internet provider.

## Escalation

If the site is affected, follow [`SiteDown.md`](SiteDown.md).

## Related

Grafana's **Hubble / DNS Overview (Namespace)** dashboard.
