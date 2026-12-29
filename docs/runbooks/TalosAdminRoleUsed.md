# Runbook: TalosAdminRoleUsed

- **Alert:** `TalosAdminRoleUsed`
- **Severity:** warning
- **Components:** the Talos API (`apid`) on the nodes, Alloy (`logging-host`), Loki's ruler (tenant `security`)
- **Related decisions:** [ADR 1033](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1033-identity-and-access/); [ADR 1005](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1005-loki-alloy-for-logs/); the [step 4.7 spec](https://docs.russetleaf.dev/specs/phase-1/4.7-cluster-access/), decision 12B

## Summary

A request reached a node's Talos API with a client certificate that holds the role `os:admin`. `apid` writes one line per request, with the roles it parsed from the client's certificate and the client's address; the alert matches `os:admin` there. [ADR 1033](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1033-identity-and-access/) makes `os:admin` "break-glass and change-time only": the daily talosconfig holds `os:reader`, so every `os:admin` request is either a planned change or use of the break-glass talosconfig (or of a certificate made from the Talos secrets bundle). The line does not name the certificate, so the alert cannot tell these apart: a planned change fires it too, and is acknowledged against the change's pull request.

## Symptoms

`TalosAdminRoleUsed` in `#rl-security`, naming the node the client connected to and the client's address. A command run against several nodes (`talosctl -n 10.10.0.11,10.10.0.12,10.10.0.13 ...`) fires once per node it connects to; one proxied through a node (`-e` one node, `-n` others) fires on the node it connected to.

## Impact

A planned change: none. Unplanned: the most powerful credential for the nodes is in use, which can read any file on them (the secrets bundle included), change their configuration, reboot or reset them; a possible compromise of the break-glass kit or of the secrets bundle, **SEV2**.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig. Queries of the Talos API's log run in Grafana (`https://monitoring.russetleaf.dev`), signed in through Dex as a member of `russetleaf-platform-admin@russetleaf.dev`, which alone reaches the organization **Security**: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **Planned or not:** is there an open or just-merged pull request whose change uses `os:admin` at this time: an OpenTofu apply of `envs/onprem` in `russetleaf-infra` (its Talos provider's client certificate is made from the secrets bundle and is expected to hold `os:admin`, which the read-only check of a day's `apid` lines before this alert merges confirms), a runbook step that names the `os:admin` talosconfig from Bitwarden (`talosctl read`, `talosctl copy`, `talosctl reboot`), the yearly talosconfig renewal (`talosctl config new` needs `os:admin`), or the break-glass rehearsal? If so, go to **Fixes**, "A planned change".
2. **What was called, and from where:**

    ```logql
    {job="talos", app="apid"} |~ `parsed peer's certificate orgs \[([^\]]* )?os:admin[ \]]`
    ```

    Each line gives the method in square brackets (`[/machine.MachineService/Read]`, `[/machine.MachineService/ApplyConfiguration]`), the result (`OK`, or an error code), and `peer=<address>:<port>`. An address other than the workstation's WireGuard address, or a method no planned change explains (`Read` of `/system/state/config.yaml`, `Reset`, `Upgrade`), points to misuse.
3. **The kit:** whoever holds the break-glass kit confirms it is sealed and complete, and that the Bitwarden item `rl-onprem - talosconfig` was not read outside a recorded change.

## Likely causes

- A planned change: an OpenTofu apply of `envs/onprem`, a runbook step that needs `os:admin`, the talosconfig renewal, the rehearsal.
- The break-glass talosconfig used in an outage (the lost-access runbook), not yet recorded in the incident thread.
- An `os:admin` talosconfig left on the workstation after a change, in use by mistake instead of the daily `os:reader` one (`~/.talos/config`).
- The break-glass talosconfig, or the secrets bundle (from which any `os:admin` certificate can be made), stolen and used.

## Fixes

- **A planned change** (no risk, no change): reply in the alert's Slack thread with the pull request's link (or the incident thread's, for break-glass use under the lost-access runbook), and let the alert resolve once the requests stop.
- **An `os:admin` talosconfig left on the workstation** (risk low, reversible, command): check that its copy is in Bitwarden (`rl-onprem - talosconfig`), delete the file, and confirm the daily one holds only `os:reader`: `talosctl config info` shows `Roles: os:reader`.
- **Unexplained:** declare a security incident (below); the break-glass kit's compromise is handled by the [break-glass kit compromise runbook](https://docs.russetleaf.dev/runbooks/break-glass-kit-compromise/), which replaces the credentials it holds.

## Escalation

Declare a security incident ([`incident-response.md`](incident-response.md)), SEV2 unless something shows data was taken or changed (SEV1), when no pull request, runbook step or incident explains the use, the client's address is not the workstation's, or the person who holds the kit denies it. Preserve the evidence first: the `apid` lines in Loki's tenant `security`, and the API server's audit log for the same minutes.

## Related

[`TalosLogsMissing.md`](TalosLogsMissing.md), which fires when a node's Talos logs stop, so this alert cannot see that node; `KubeBreakGlassAdminUsed.md`, the alert for the break-glass kubeconfig, which merges with the switch to kubelogin; the [lost-access runbook](https://docs.russetleaf.dev/runbooks/lost-access/), whose break-glass rehearsal tests this alert.
