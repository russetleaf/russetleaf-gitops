# Runbook: DmarcSpoofedSender

- **Alert:** `DmarcSpoofedSender`
- **Severity:** warning
- **Components:** parsedmarc (`dmarc`), Loki's tenant `security`, the domain's SPF, DKIM and DMARC records
- **Related decisions:** [ADR 1058](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1058-security-detections-as-code/); [ADR 1059](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1059-google-workspace-identity/); the [step 7.16 spec](https://docs.russetleaf.dev/specs/phase-1/7.16-mail-and-identity-monitoring/)

## Summary

A receiver's DMARC aggregate report names mail with `russetleaf.dev` in its From header that failed DMARC, sent from the address in the alert's `source_ip_address` label, which is outside Google's network (AS15169, from parsedmarc's IP database, not from reverse DNS, which the address's owner can set to anything). Amazon SES is not exempted: SES signs the domain's mail with aligned DKIM, so a failing SES record means its signing is broken. Either someone is sending mail as the domain, or a service the project uses sends without SPF or DKIM for russetleaf.dev.

## Symptoms

`DmarcSpoofedSender` in `#rl-security`, often with `DmarcNewSource` for the same address.

## Impact

While the DMARC policy is `p=none` ([improvement I1-5](https://docs.russetleaf.dev/phase-1-russetleaf-dev/improvements/)), receivers deliver such mail, so the domain's name can be used for phishing. **SEV3** for a handful of messages from one address; **SEV2** when the counts are large or the mail targets the project's users or suppliers.

## Checks

Queries run in Grafana (`https://monitoring.russetleaf.dev`), signed in as the admin account: **Explore**, the organization **Security** (the organization switcher at the top of the menu), data source **Loki**.

1. **The records for the address,** replacing `<address>` with the alert's `source_ip_address`:

    ```text
    {job="parsedmarc", report_type="aggregate"} | json | source_ip_address="<address>"
    ```

    Look at `count` (messages), `org_name` (the receiver), `source_reverse_dns`, `source_as_name`, `envelope_from`, `spf_results` and `dkim_domains`.
2. **Whose address it is:** `whois <address>` and `dig -x <address> +short` on the workstation. A mail service the project signed up for (a newsletter tool, a ticketing system) points to a sender that needs SPF or DKIM; an unknown hosting provider or a residential network points to spoofing.

## Likely causes

- A new service sending as russetleaf.dev without SPF or DKIM for the domain.
- Spoofing: mail forged with the domain in the From header.
- A forwarder or mailing list that changed genuine mail and broke its DKIM signature, reported under the forwarder's address.

## Fixes

- **A service the project uses** (risk low, reversible, a change in `russetleaf-infra`): add its DKIM records, or its SPF include, to russetleaf.dev's DNS in `envs/onprem` by pull request, from the service's own setup page.
- **Spoofing:** nothing stops it at the source; the defense is the DMARC policy. Record the address and counts in the incident thread, and bring forward [improvement I1-5](https://docs.russetleaf.dev/phase-1-russetleaf-dev/improvements/) (`quarantine`, then `reject`) once only Google and SES appear as legitimate senders.
- **A forwarder:** no change; note the forwarder in the incident thread so it is recognized next time.

## Escalation

Large counts, or mail aimed at the project's users or suppliers: declare a security incident ([`incident-response.md`](incident-response.md)) and warn the recipients through another channel.

## Related

[`DmarcNewSource.md`](DmarcNewSource.md); [`DmarcReportsStopped.md`](DmarcReportsStopped.md); `platform/dmarc/README.md`.
