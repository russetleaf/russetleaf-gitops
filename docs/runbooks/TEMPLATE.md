# Runbook: <AlertName or situation>

- **Alert:** `<AlertName>` (or "none": a runbook for a situation, not an alert)
- **Severity:** critical | warning
- **Components:** <the components involved>
- **Related decisions:** <links to the ADRs on docs.russetleaf.dev>

## Summary

What the alert means, in two or three sentences.

## Symptoms

What the operator sees: the Slack message, the dashboards, what users notice.

## Impact

What is broken or at risk while it lasts, and how it maps to an incident's severity (SEV1, SEV2 or SEV3, in [`incident-response.md`](incident-response.md)).

## Checks

The exact commands and queries, in order, each followed by its **Expected** result. Commands run from the workstation with the operator's kubeconfig. The first check brings the WireGuard tunnel up and confirms which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

A runbook that uses `argocd ... --core` notes the kubeconfig's namespace and sets it to `argocd` before the first such command (`kubectl config view --minify -o jsonpath='{..namespace}'; echo`, then `kubectl config set-context --current --namespace=argocd`), and sets it back at the end of its fixes, since `set-context` changes the kubeconfig itself, not only the terminal.

## Likely causes

The causes seen or expected, most likely first.

## Fixes

Each fix with its **risk**, whether it is **reversible**, and whether it is a **Git change** (a pull request to this repository, which Argo CD applies) or a **command**, followed by its **Expected** result (a rollout's status, the pods ready, a resource `READY` `True`). A command that changes the cluster outside Git is recorded in the incident thread and followed by a pull request.

## Escalation

When to declare an incident, and what to hand off to (another runbook, a vendor's support).

## Related

Dashboards, other runbooks, postmortems.
