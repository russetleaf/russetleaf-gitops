# Runbook: DmarcNewSource

- **Alert:** `DmarcNewSource`
- **Severity:** warning
- **Components:** parsedmarc (`dmarc`), Loki's tenant `security`
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); the [step 7.16 spec](https://docs.russetleaf.dev/specs/phase-1/7.16-mail-and-identity-monitoring/)

## Summary

A report received in the last hour names the address in the alert's `source_ip_address` label as a sender of mail for russetleaf.dev, and no report in the 30 days before named it (the tenant `security` keeps 90 days, its override in Loki's values). It fires whether the mail passed DMARC or not; a new Google or SES address is common, a new provider is not.

## Symptoms

`DmarcNewSource` in `#rl-security`; it resolves after an hour on its own, since the address then leaves the alert's one-hour window.

## Impact

None by itself: it is the first sign of a new sender. **SEV3** at most, unless `DmarcSpoofedSender` fires for the same address, when that runbook applies.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`): **Explore**, the organization **Security**, data source **Loki**.

1. **The address's records,** replacing `<address>`:

    ```text
    {job="parsedmarc", report_type="aggregate"} | json | source_ip_address="<address>"
    ```

    `dmarc_aligned` `true` and `source_base_domain` `google.com` or `amazonses.com`: a new server of a known sender. `dmarc_aligned` `false`: follow [`DmarcSpoofedSender.md`](DmarcSpoofedSender.md).

## Likely causes

- Google or SES sending from an address not seen before.
- A new service sending as russetleaf.dev.
- Spoofing (with `DmarcSpoofedSender`).

## Fixes

- **A known sender:** none.
- **A new service:** confirm the operator signed up for it, and give it SPF or DKIM for the domain as in [`DmarcSpoofedSender.md`](DmarcSpoofedSender.md).

## Escalation

An unknown sender passing DMARC means mail was sent through one of the project's own accounts (Google Workspace or SES): treat it as a credential leak and follow `credential-leak.md` in `russetleaf-docs` ([the runbook index](https://docs.russetleaf.dev/runbooks/)).

## Related

[`DmarcSpoofedSender.md`](DmarcSpoofedSender.md); [`DmarcReportsStopped.md`](DmarcReportsStopped.md).
