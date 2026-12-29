# Runbook: incident response

- **Alert:** none; any critical alert, or the operator's judgment, starts it
- **Severity:** all
- **Components:** every site
- **Related decisions:** [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/) (this process), [ADR 1023](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1023-reliability-practice/) (postmortems), [ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/) (evidence)

## Summary

How one operator handles anything that goes wrong: decide the severity, open the incident thread, work in a fixed order, and hand off. The thread in `#rl-critical` is the timeline, and becomes the postmortem's.

## Symptoms

A critical alert in `#rl-critical` (from Alertmanager, the heartbeat or the uptime check), a warning that turns out to matter, a report from a visitor, or something the operator notices.

## Impact

| Severity | Meaning | Examples | Response |
|---|---|---|---|
| **SEV1** | The site is down, data is at risk, or a security incident is confirmed | `SiteDown`, `TunnelDown`, the uptime check failing; a confirmed compromise; personal data exposed; a leaked credential | Act now; post updates in the thread at least every 30 minutes; postmortem required |
| **SEV2** | Degraded, redundancy lost, or a security signal to investigate | One node down; `CiliumAgentNotReady` on one node; a high GuardDuty finding; backups failing | Act the same day; postmortem required |
| **SEV3** | No user impact | A warning alert; a failed scheduled scan | Fix in normal work; no postmortem |

An alert's `severity` label suggests the level: `critical` is SEV1 or SEV2, `warning` is SEV3 unless the operator judges it worse.

## Checks

1. **Decide the severity** from the table above. When unsure between two, take the higher; it can be lowered later in the thread.
2. **Declare it** (SEV1 and SEV2): post in `#rl-critical`, as a new message, not a reply:

    ```text
    SEV<n> declared <time, New York>: <what is wrong, in one line>.
    Known: <what the alerts and checks show>.
    Following: <runbook>.
    ```

3. **Record everything in that message's thread,** as it happens: each command run and its result, each finding, each decision and why. Times are New York time.
4. **Follow the alert's runbook** (its `runbook_url`), or for a situation without an alert, the runbook the [runbook index](https://docs.russetleaf.dev/runbooks/) names.

## Likely causes

Each alert's runbook lists its own.

## Fixes

Work in this order, and say in the thread when each stage ends:

1. **Stabilize:** stop the harm from growing (take the affected component out of service, revert the change that caused it, block the attack). Changes go through Git and Argo CD; only in a SEV1 when GitHub or Argo CD is down, or too slow to contain an attack, through the emergency-change runbook ([`emergency-change.md`](emergency-change.md), step 7.14), with every command posted in the thread and a pull request within 24 hours.
2. **Preserve evidence** (security incidents): before deleting, restarting or rebuilding anything, keep what the forensics runbook (`compromised-container.md`, step 7.13) asks for; logs and metrics older than their retention are lost.
3. **Recover:** restore the service, then check it the way the alert would (the alert resolves, the site loads from outside).
4. **Hand off:** a leaked credential to the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/); personal data exposed to the breach runbook (`personal-data-breach.md`), whose 72-hour clock starts when the exposure is found; SEV1 and SEV2 to a postmortem.

Close the incident with a last message in the thread: `Resolved <time>: <the cause, in one line>. Postmortem: <link, or "not needed" for SEV3>.`

## Escalation

The operator works alone, so escalation is to the providers: Cloudflare, AWS or GitHub support for their outages (their status pages first), and the vendor's security contact for a vulnerability in their product.

## Related

- **The postmortem:** written from the thread's timeline, with [ADR 1023](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1023-reliability-practice/)'s template, within a week of a SEV1 or SEV2.
- **The other runbooks:** the [runbook index](https://docs.russetleaf.dev/runbooks/).
- **Rehearsal:** a tabletop of a SEV2 (one node down) twice a year, following this runbook in a test thread.
