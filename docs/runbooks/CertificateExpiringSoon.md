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

Commands run from the workstation with the operator's kubeconfig. First, bring the WireGuard tunnel up and confirm which cluster `kubectl` talks to:

```bash
nmcli connection up rl-onprem-vpn
ping -c 3 10.10.0.1
kubectl config current-context
```

**Expected:** `Connection successfully activated`; `3 received` from the router, `10.10.0.1`; then `admin@rl-onprem`. If the context differs, stop: the commands below would run against another cluster. Switch with `kubectl config use-context admin@rl-onprem` and run the block again.

`argocd ... --core` reads the namespace of the kubeconfig's current context, so before the first `argocd` command, note that namespace and set it to `argocd`:

```bash
kubectl config view --minify -o jsonpath='{..namespace}'; echo
kubectl config set-context --current --namespace=argocd
```

**Expected:** the current namespace (an empty line means `default`; note it, since `set-context` changes the kubeconfig itself, not only this terminal), then `Context "admin@rl-onprem" modified.` The end of [Fixes](#fixes) sets it back.

1. **The certificate and its last request:**

    ```bash
    kubectl -n <namespace> describe certificate <name>
    kubectl -n <namespace> get certificaterequests --sort-by=.metadata.creationTimestamp
    ```

    The `Events` and the request's conditions say why renewal failed.

2. **The issuer:** `kubectl get clusterissuers` shows `internal-ca`, `internal-ca-root` and `internal-ca-selfsigned` `READY` `True`.

3. **cert-manager itself:** `kubectl -n cert-manager get pods` and `kubectl -n cert-manager logs deploy/cert-manager --tail=50`.

    **Expected:** the `cert-manager`, `cert-manager-cainjector` and `cert-manager-webhook` pods `Running` with every container ready (`1/1`). In the log, lines with `error` name the certificate or the issuer that fails; none means cert-manager itself is working and the cause is in Checks 1 or 2.

## Likely causes

- The issuer is not ready (the intermediate's Secret missing, or the intermediate itself expiring).
- cert-manager's pods are down.
- A certificate's spec changed to something the issuer refuses.

## Fixes

- **A failed request** (risk low, reversible, command): delete the failed `CertificateRequest` (`kubectl -n <namespace> delete certificaterequest <name>`); cert-manager creates a new one. Then `kubectl -n <namespace> get certificate <name>` and `kubectl -n <namespace> get certificate <name> -o jsonpath='{.status.notAfter}'; echo`.

    **Expected:** `certificaterequest.cert-manager.io "<name>" deleted`; a new request in Check 1; the certificate `READY` `True`, with a `notAfter` later than before, and the alert resolves.

- **The issuer not ready** (risk medium, command): follow [`CertificateNotReady.md`](CertificateNotReady.md) for the CA's own certificates; the internal CA's root is restored as the disaster recovery plan's bootstrap order describes.

    **Expected:** Check 2 shows every issuer `READY` `True`; then the failed request is retried as above.

- **cert-manager down:** `argocd app sync cert-manager --core`, or revert a recent change to it.

    **Expected:** `Sync Status:` `Synced` and `Health Status:` `Healthy` in the sync's output, and Check 3 shows the pods `Running` and `1/1`.

**Once done,** set the kubeconfig's namespace back, to the one noted in Checks if it was not `default`:

```bash
kubectl config set-context --current --namespace=default
```

**Expected:** `Context "admin@rl-onprem" modified.`

## Escalation

If the certificate is the internal root or intermediate, treat it as SEV2: every internal certificate depends on it.

## Related

[`CertificateNotReady.md`](CertificateNotReady.md); the internal CA in `platform/internal-ca/`.
