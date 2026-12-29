# Runbook: CertificateNotReady

- **Alert:** `CertificateNotReady`
- **Severity:** warning
- **Components:** cert-manager, the internal CA
- **Related decisions:** [ADR 1028](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1028-internal-pki/)

## Summary

A cert-manager certificate has not been ready for 15 minutes: cert-manager has not issued or renewed it.

## Symptoms

`CertificateNotReady` in `#rl-onprem-alerts`, naming the certificate.

## Impact

A new certificate is missing, or an old one is not being renewed: **SEV3**, unless the workload using it fails (then SEV2).

## Checks

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

1. **The certificate:** `kubectl -n <namespace> describe certificate <name>`; its conditions and events give the reason.
2. **Its requests** (the internal CA has no ACME orders): `kubectl -n <namespace> get certificaterequests` and `kubectl -n <namespace> describe certificaterequest <newest>`.
3. **The issuer:** `kubectl get clusterissuers` (all `READY` `True`) and `kubectl -n cert-manager get certificates` (the CA's own, `internal-ca-root` and `internal-ca-intermediate`, ready).

## Likely causes

- The issuer is not ready.
- The certificate's spec is invalid (an algorithm or a name the issuer refuses).
- cert-manager's webhook or controller is down.

## Fixes

- **An invalid spec** (risk low, reversible, Git): fix the `Certificate` in Git.

    **Expected:** once Argo CD has applied it, `kubectl -n <namespace> get certificate <name>` shows `READY` `True`, and the alert resolves.

- **A stuck request** (risk low, reversible, command): delete the failed `CertificateRequest` (`kubectl -n <namespace> delete certificaterequest <name>`).

    **Expected:** `certificaterequest.cert-manager.io "<name>" deleted`; a new request in Check 2; then the certificate `READY` `True`.

- **The CA's own certificate not ready** (risk medium, command): check the Secrets `internal-ca-root` and `internal-ca-intermediate` in `cert-manager`; a missing root is restored from Bitwarden as the disaster recovery plan describes.

    **Expected:** `kubectl -n cert-manager get secrets internal-ca-root internal-ca-intermediate` lists both; Check 3 shows every issuer and both CA certificates `READY` `True`.

## Escalation

If it is the CA's own certificate, treat it as SEV2.

## Related

[`CertificateExpiringSoon.md`](CertificateExpiringSoon.md).
