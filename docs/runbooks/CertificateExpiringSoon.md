# Runbook: CertificateExpiringSoon

- **Alert:** `CertificateExpiringSoon`
- **Severity:** warning
- **Components:** cert-manager, the internal CA
- **Related decisions:** [ADR 1028](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1028-internal-pki/)

## Summary

A cert-manager certificate expires in under 14 days. cert-manager renews at two thirds of a certificate's life, so this one has failed to renew.

## Symptoms

`CertificateExpiringSoon` in `#rl-onprem-alerts`, naming the certificate; often `CertificateNotReady` for the same one.

## Impact

None until it expires: **SEV3**, rising to SEV2 within 3 days of expiry. An expired internal certificate breaks the TLS connections that use it (MariaDB's, from step 4.5).

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig; `argocd ... --core` needs the context's namespace set once: `kubectl config set-context --current --namespace=argocd`.

1. **The certificate and its last request:**

    ```bash
    kubectl -n <namespace> describe certificate <name>
    kubectl -n <namespace> get certificaterequests --sort-by=.metadata.creationTimestamp
    ```

    The `Events` and the request's conditions say why renewal failed.
2. **The issuer:** `kubectl get clusterissuers` shows `internal-ca`, `internal-ca-root` and `internal-ca-selfsigned` `READY` `True`.
3. **cert-manager itself:** `kubectl -n cert-manager get pods` and `kubectl -n cert-manager logs deploy/cert-manager --tail=50`.

## Likely causes

- The issuer is not ready (the intermediate's Secret missing, or the intermediate itself expiring).
- cert-manager's pods are down.
- A certificate's spec changed to something the issuer refuses.

## Fixes

- **A failed request** (risk low, reversible, command): delete the failed `CertificateRequest`; cert-manager creates a new one.
- **The issuer not ready** (risk medium, command): follow `CertificateNotReady.md` for the CA's own certificates; the internal CA's root is restored as the disaster recovery plan's bootstrap order describes.
- **cert-manager down:** `argocd app sync cert-manager --core`, or revert a recent change to it.

## Escalation

If the certificate is the internal root or intermediate, treat it as SEV2: every internal certificate depends on it.

## Related

[`CertificateNotReady.md`](CertificateNotReady.md); the internal CA in `platform/internal-ca/`.
