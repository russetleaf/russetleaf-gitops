# Runbook: cluster compromise

- **Alert:** none: a situation (cluster-admin rights, or root on a node, in an attacker's hands), usually reached from a Falco node alert, `KubeRBACChangedOutsideArgoCD`, `KubeBreakGlassAdminUsed` or `KubeWorkloadCreatedOutsideArgoCD` that the operator did not cause
- **Severity:** SEV1
- **Components:** the on-premises cluster `rl-onprem` (its three nodes, etcd, Talos), every credential the cluster holds, the data it serves
- **Related decisions:** [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/) (order of work), [ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/) (evidence first; no whole-node images on premises), [ADR 1033](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1033-identity-and-access/) (roles and break-glass)

> [!WARNING]
> **Draft until rehearsed.** Written on 2026-12-29 in Phase 1 [step 7.14](https://docs.russetleaf.dev/specs/phase-1/7.14-incident-runbooks/). It is rehearsed by the step 7.14 tabletop ("Falco shows a shell on a node, and the audit log shows a new ClusterRoleBinding nobody made"), not by a drill, since a real run rebuilds the cluster. The verifier checks its commands before it is followed. It depends on the forensics runbook and evidence bucket (step 7.13), which are marked **Pending** where they are used.

## Summary

When an attacker may hold cluster-admin or root on a node, nothing the cluster reports can be trusted, and no part of it can be cleaned in place: etcd, every Secret, every node's disk and the Talos machine secrets must all be treated as known to the attacker. The response preserves evidence first, contains by cutting the cluster off, revokes every credential the cluster could reach, then rebuilds from zero with **new** Talos secrets in the [disaster recovery plan](https://docs.russetleaf.dev/phase-1-russetleaf-dev/disaster-recovery/)'s bootstrap order, restores data from a backup taken before the compromise (never an etcd snapshot, which would bring back the attacker's objects), checks the repositories and images for tampering, and serves traffic again only when the criteria at the end are met.

## Symptoms

- A ClusterRoleBinding, a privileged DaemonSet, a mutating webhook or a static pod nobody made; `KubeRBACChangedOutsideArgoCD`, `KubeAdmissionWebhookChanged` or `KubeTokenSecretCreated` in `#rl-security` with an unknown user.
- A Falco alert for a shell or an unexpected process on a node (not in a container), or `talosctl` activity the operator did not cause.
- `KubeBreakGlassAdminUsed` when the operator did not use break-glass.
- The forensics runbook (`compromised-container.md`) finding that an attacker escaped a container or held a token with cluster-wide rights.

## Impact

Everything the cluster serves or holds is at risk: the site, its database (personal data), and every credential in its Secrets (the AWS keys for External Secrets, backups and media, the token of the Cloudflare Tunnel `rl-onprem`, the Slack webhooks). Declare **SEV1** ([`incident-response.md`](incident-response.md)); the site is taken offline in the containment stage and stays offline until the rebuild is checked, which takes a day or more. If personal data may have been read, the breach runbook's 72-hour clock starts when that is found.

## Checks

Commands run from the workstation with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`). This section changes nothing, and is kept short: its purpose is to confirm the compromise, not to investigate it, which the forensics runbook does on preserved evidence. Post each command and its result in the incident thread.

**1. Who has cluster-wide rights:**

```bash
kubectl get clusterrolebindings -o json \
  | jq -r '.items[] | select(.roleRef.name == "cluster-admin" or .roleRef.name == "platform-admin") | [.metadata.name, .metadata.creationTimestamp, ([.subjects[]? | .kind + ":" + .name] | join(","))] | @tsv'
argocd app diff rbac --core
```

Expected: only the bindings in `platform/rbac/` and the system's own (`cluster-admin` to `system:masters`); `argocd app diff rbac --core` (with the context's namespace set to `argocd`: `kubectl config set-context --current --namespace=argocd`) shows no difference. A binding not in Git, or a subject nobody knows, confirms the compromise. If the operator's own sign-in fails or behaves unexpectedly, use break-glass by the lost-access runbook (`lost-access.md`, step 4.7) and say so in the thread.

**2. Workloads with host access:**

```bash
kubectl get pods -A -o json \
  | jq -r '.items[] | select(.spec.hostPID or .spec.hostNetwork or ([.spec.containers[].securityContext.privileged] | any)) | [.metadata.namespace, .metadata.name, .spec.nodeName] | @tsv'
```

Expected: only the platform's own (Cilium, the monitoring and logging agents that need the host, and, during forensics, the toolkit pod in `forensics`). Anything else confirms the compromise. Record the time of the earliest unknown object (its `creationTimestamp`, and the audit log in Loki's `security` tenant): the data restore uses a backup from before it.

## Likely causes

- A container escape from a compromised workload (WordPress, a runner).
- A leaked credential with cluster-wide rights: the break-glass kubeconfig, a talosconfig, or a service-account token.
- A compromised image or Helm chart admitted by Argo CD ([`supply-chain-compromise.md`](supply-chain-compromise.md)).

## Fixes

Work in this order, and post in the thread when each stage ends. Nothing in the cluster is deleted before stage 1 ends.

**1. Preserve evidence.** Follow the forensics runbook (`compromised-container.md`, step 7.13; **Pending**) for each affected pod and node: memory, network state and the writable layer of the affected containers, a packet capture of the affected node, and an export of the logs (Loki's `apps` and `security` tenants, the Kubernetes audit log, which is also archived in the Log Archive account's `rl-org-k8s-audit-<suffix>` bucket) before their retention ends. Take an etcd snapshot as evidence only, never to restore:

```bash
talosctl -n <control-plane node IP> etcd snapshot "${HOME}/rl-evidence/rl-onprem-etcd-$(date -u +%Y%m%dT%H%M%SZ).snapshot"
```

Expected: `etcd snapshot saved to "<path>"` and its size. The talosconfig with `os:admin` is the break-glass one (Bitwarden item `rl-onprem - talosconfig`); the daily `os:reader` one cannot take a snapshot. Hash every file with `sha256sum` into a manifest and upload them to the evidence bucket as the forensics runbook says (**Pending**, step 7.13: the bucket `rl-org-forensic-evidence-<suffix>` and the workstation profile for the `forensic-upload` permission set, which has no name yet: pending: the naming standard has no row).

**2. Contain: take the cluster off the internet.** In this order, each posted in the thread:

1. **The tunnel:** in the Cloudflare dashboard (sign-in: **Sign in with Google**, choosing the personal Google Account, then a touch of `yubikey-primary` at Google and again at Cloudflare; the password fallback is in the Bitwarden item `Cloudflare russetleaf - operator login`), open **Zero Trust**, then **Networks**, then **Tunnels**; select the tunnel `rl-onprem` and, from its menu, refresh its token, which disconnects the running `cloudflared` pods. Expected: the tunnel's status turns **Down** (or **Inactive**) and `https://russetleaf.dev` returns Cloudflare's error page. The click path is checked by the verifier against Cloudflare's tunnel pages before it is followed.
2. **The nodes' outbound access:** unplug each node's network cable, once its captures in stage 1 are done. The nodes keep running, so nothing in memory is lost, and the attacker loses any connection out.

**3. Revoke every credential the cluster could reach.** The attacker may have read every Secret, so every credential in the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/)'s inventory that the cluster holds, or that the nodes or the workstation's cluster credentials could reach, is revoked and replaced by that runbook's own rows, starting with those that reach outside the cluster: the External Secrets bootstrap key, the database backup and restore keys, the media key and the SES SMTP credentials (AWS IAM users in `russetleaf-onprem`), the tunnel's token (already refreshed above), the Slack incoming webhooks for `#rl-onprem-alerts` and `#rl-security`, the heartbeat URL, the self-hosted runners' GitHub App key, the Grafana admin password, the Google OAuth client secret `rl-onprem-access`, and the Talos client credentials and secrets bundle. For each, the runbook's check for use since the time recorded in check 2 is run, in the organization trail for the AWS keys.

**4. Rebuild from zero, with new Talos secrets.** Follow the [disaster recovery plan](https://docs.russetleaf.dev/phase-1-russetleaf-dev/disaster-recovery/)'s "Bootstrap order from zero", from its step 5 (on-premises infrastructure), with these differences, which are what make it a rebuild after a compromise and not a recovery:

- **Every node is reinstalled** from the Talos image, as the [Talos nodes setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/talos-nodes/) installs it, its disks wiped and its TPM enrollment redone; no node rejoins with its old disk.
- **New Talos secrets:** a new bundle is generated, never the one in Bitwarden, since the attacker may hold it. The new bundle replaces `rl-onprem - Talos secrets bundle, part <n> of <total>` in Bitwarden, the old items renamed with `(retired v<n>)` after the subject as the naming standard sets, and is imported into OpenTofu's state in place of the old one, as `russetleaf-infra`'s `envs/onprem` README describes for the first import. The new `rl-onprem - talosconfig` and `rl-onprem - break-glass kubeconfig` follow from it. Each new Bitwarden item is checked by the account sign-in guide's [check of a new Bitwarden item](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/account-sign-in/#checking-a-new-bitwarden-item).
- **No etcd snapshot is restored:** the cluster's objects come from `russetleaf-gitops` through Argo CD, after the repository check in stage 6.
- **The internal CA:** a new root ("A new root" in the disaster recovery plan), since the old root's key was in the cluster.

**5. Restore data from before the compromise.** The database comes from the newest backup in `rl-onprem-db-backups-9qod2kqx` taken before the time recorded in check 2, by the disaster recovery plan's data stage; if the compromise is older than that bucket's backups reach, from the monthly copies in the Backup account. Then, as that stage says: re-apply the erasure log (step 5.12; **Pending**: the re-apply command is not built yet, so until it is, each logged subject is erased by hand as the data-subject request runbook does), run the rotation job ([`platform/secret-rotation/README.md`](../../platform/secret-rotation/README.md), "Running it by hand"), flush the object cache, and check the media bucket for objects changed since that time.

**6. Check the repositories and images for tampering,** before Argo CD syncs from them:

- Every commit on `main` of each repository since the time in check 2 is signed by a known key and merged through a reviewed pull request (`git log --show-signature <commit before the compromise>..origin/main` shows `Good signature` from the operator's signing key, or GitHub's web-flow key for squash merges).
- The organization's audit log (GitHub, the organization's **Settings**, **Logs**, **Audit log**) shows no change to rulesets, members, deploy keys, GitHub Apps or Actions secrets that the operator did not make.
- Every image digest the rebuilt cluster is to run passes [`supply-chain-compromise.md`](supply-chain-compromise.md)'s check 3 (the trusted signer, a commit before the compromise or after a reviewed fix).

Any finding here moves the incident into [`supply-chain-compromise.md`](supply-chain-compromise.md) before the rebuild goes on.

**7. Serve traffic again** only when every one of these holds, each posted in the thread:

1. Every node is reinstalled, and the cluster runs on the new Talos secrets (the old talosconfig is refused: `talosctl -n <node IP> version` with it fails its TLS check).
2. Argo CD shows every Application `Synced` and `Healthy` from a `main` that stage 6 checked, and check 1 and check 2 above show only what Git defines.
3. Every credential in stage 3 is replaced, each old one refused where the service allows trying it, and no use of any since the compromise is unexplained.
4. The database is restored from before the compromise, the erasure log re-applied, and the rotation job has run.
5. Falco, the audit alerts and the uptime check are running and reporting to Slack.

Then a new tunnel token is set in the cluster (by the credential leak runbook's row for the tunnel's token), the nodes' cables are reconnected, and `https://russetleaf.dev` is checked from outside.

**8. Hand off:**

- Personal data that may have been read: the personal-data breach runbook (`personal-data-breach.md`, step 5.12; **Pending**: not on `russetleaf-docs` `main` yet).
- The postmortem, within a week, with the time from detection to each stage.

## Escalation

- An attacker who reached AWS beyond the cluster's own keys (actions in the organization trail outside the keys' permissions): the disaster recovery plan's account compromise scenario.
- A compromise that started in the pipeline: [`supply-chain-compromise.md`](supply-chain-compromise.md).
- Sidero Labs (Talos) and the Kubernetes security response team, for a vulnerability in their software that made the compromise possible.

## Related

- [`incident-response.md`](incident-response.md), [`emergency-change.md`](emergency-change.md), [`wordpress-compromise.md`](wordpress-compromise.md), [`supply-chain-compromise.md`](supply-chain-compromise.md).
- The [disaster recovery plan](https://docs.russetleaf.dev/phase-1-russetleaf-dev/disaster-recovery/) (bootstrap order, data restores), the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/) (the inventory).
- Talos: [disaster recovery](https://docs.siderolabs.com/talos/v1.14/build-and-extend-talos/cluster-operations-and-maintenance/disaster-recovery) (`talosctl etcd snapshot`). Cloudflare: [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/).
- The [runbook index](https://docs.russetleaf.dev/runbooks/).
