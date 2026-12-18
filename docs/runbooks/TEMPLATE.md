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

The exact commands and queries, in order, each with what to look for. Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig.

## Likely causes

The causes seen or expected, most likely first.

## Fixes

Each fix with its **risk**, whether it is **reversible**, and whether it is a **Git change** (a pull request to this repository, which Argo CD applies) or a **command**. A command that changes the cluster outside Git is recorded in the incident thread and followed by a pull request.

## Escalation

When to declare an incident, and what to hand off to (another runbook, a vendor's support).

## Related

Dashboards, other runbooks, postmortems.
