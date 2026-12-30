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

Expected: `etcd snapshot saved to "<path>"` and its size. The talosconfig with `os:admin` is the break-glass one (Bitwarden item `rl-onprem - talosconfig`); the daily `os:reader` one cannot take a snapshot. Hash every file with `sha256sum` into a manifest and upload them to the evidence bucket as the forensics runbook says (**Pending**, step 7.13: the bucket `rl-org-forensic-evidence-<suffix>` and the workstation profile for the `forensic-upload` permission set, proposed as `rl-logs-forensic-upload`, **pending the operator**: a new naming-standard rule, [step 7.14 spec](https://docs.russetleaf.dev/specs/phase-1/7.14-incident-runbooks/), decision 2).

**2. Contain: take the cluster off the internet.** **Pending the operator:** this stage goes beyond the step 7.14 spec's Approach and rotates a credential, so it waits on the spec's decision 4 ([step 7.14 spec](https://docs.russetleaf.dev/specs/phase-1/7.14-incident-runbooks/); recommendation A, keep it as written). In this order, each posted in the thread:

1. **The tunnel: rotate its token and disconnect the running connectors.** Open `https://dash.cloudflare.com/?to=/:account/tunnels` and sign in: **Sign in with Google**, choosing the personal Google Account, then a touch of `yubikey-primary` (with its FIDO2 PIN, Bitwarden item `YubiKeys - PINs`) at Google and again at Cloudflare; the password fallback is in the Bitwarden item `Cloudflare russetleaf - operator login`. Then, in the words of [Cloudflare's tunnel token page](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/remote-tunnel-permissions/):
    1. "go to Networking > Tunnels".
    2. "Select a tunnel to open its detail page.": the tunnel `rl-onprem`.
    3. "On the Overview tab, in the Tunnel token card, select Rotate token."
    4. "Select Also disconnect existing replicas." Without this option, the `cloudflared` replicas already connected stay active with the old token, and the site stays reachable through them.
    5. "Select Rotate token to confirm."
    6. "Copy the new token from the dialog."

    Expected: the tunnel's status turns **Down** (or **Inactive**) within a minute and `https://russetleaf.dev` returns Cloudflare's error page.
2. **Save the new token in Bitwarden** at once, while the dialog still shows it, since stage 7 compares it with the token the rebuild puts back into service (**pending the operator**: keeping this copy in Bitwarden is a new place the credential is kept, [step 7.14 spec](https://docs.russetleaf.dev/specs/phase-1/7.14-incident-runbooks/), decision 3; until it is answered, skip this item and its checks. Under option B the token reaches the cluster only through the rebuild's apply of `envs/onprem` in stage 7, which writes the tunnel's current token to Secrets Manager, with no copy kept by hand; under option A, stage 7's comparison of this item with that secret also applies): in the Bitwarden desktop app, with the app showing the project's account, create a **Login** item named `Cloudflare russetleaf - rl-onprem tunnel token` (the naming standard's rule for a token: `<provider> <account> - <purpose>`), the token pasted into its **Password** field, and select **Save**; then clear the clipboard by copying any other text. **Check the item** ([check of a new Bitwarden item](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/account-sign-in/#checking-a-new-bitwarden-item)), **found**: in a terminal, first check the CLI:

    ```bash
    export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
    bw status | jq -r '"project vault: \(if ((.userEmail // "") | endswith("@russetleaf.dev")) then "yes" else "NO" end)", (if .status == "unlocked" then "Bitwarden unlocked" else "Bitwarden LOCKED" end)'
    ```

    Expected: `project vault: yes`, then `Bitwarden unlocked`. Only on `Bitwarden LOCKED`, unlock it in a block of its own; `bw unlock` asks `Master password:`, the Bitwarden master password of the project's account, typed from memory:

    ```bash
    export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
    export BW_SESSION="$(bw unlock --raw)"
    ```

    Then:

    ```bash
    n='Cloudflare russetleaf - rl-onprem tunnel token'
    bw sync
    bw list items --search "${n}" | jq -r --arg n "${n}" '[.[] | select(.name == $n)] | "\(length) item(s) named \($n)", (.[] | "password: \(if (.login.password // "") == "" then "empty" else "set" end)")'
    ```

    Expected: `Syncing complete.`, `1 item(s) named Cloudflare russetleaf - rl-onprem tunnel token`, `password: set`.

    **Works,** at once: the value read from the item equals the token Cloudflare now holds for the tunnel. The dashboard's Tunnel token card copies the current token ([Cloudflare's tunnel token page](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/remote-tunnel-permissions/)), so the command below waits at its prompt while the token is copied, then compares the clipboard with the item without printing either, and clears the clipboard. Paste the block; the last line waits with `Copy the token, then press Enter:`; on the tunnel `rl-onprem`'s **Overview** tab, in the **Tunnel token** card, select the copy button; then press **Enter** in the terminal:

    ```bash
    n='Cloudflare russetleaf - rl-onprem tunnel token'
    read -r -p 'Copy the token, then press Enter: ' _; wl-paste -n | cmp -s - <(bw list items --search "${n}" | jq -j --arg n "${n}" '.[] | select(.name == $n) | .login.password') && echo "Token matches" || echo "Token DIFFERS"; wl-copy --clear
    ```

    Expected: `Token matches`. On `Token DIFFERS`, edit the item's **Password** field with the token from the card, select **Save**, and run the block again. The prompt and the comparison are on one line so that the shell has read the whole block before `read` waits.
3. **The nodes' outbound access:** unplug each node's network cable, once its captures in stage 1 are done. The nodes keep running, so nothing in memory is lost, and the attacker loses any connection out.

**3. Revoke every credential the cluster could reach.** The attacker may have read every Secret, so every credential in the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/)'s inventory that the cluster holds, or that the nodes or the workstation's cluster credentials could reach, is revoked and replaced by that runbook's own rows, starting with those that reach outside the cluster: the External Secrets bootstrap key, the database backup and restore keys, the media key and the SES SMTP credentials (AWS IAM users in `russetleaf-onprem`), the tunnel's token (already refreshed above), the Slack incoming webhooks for `#rl-onprem-alerts` and `#rl-security`, the heartbeat URL, the self-hosted runners' GitHub App key, the Grafana admin password, the Google OAuth client secret `rl-onprem-access`, and the Talos client credentials and secrets bundle. For each, the runbook's check for use since the time recorded in check 2 is run, in the organization trail for the AWS keys.

**4. Rebuild from zero, with new Talos secrets.** Follow the [disaster recovery plan](https://docs.russetleaf.dev/phase-1-russetleaf-dev/disaster-recovery/)'s "Bootstrap order from zero", from its step 5 (on-premises infrastructure), with these differences, which are what make it a rebuild after a compromise and not a recovery:

- **Every node is reinstalled** from the Talos image, as the [Talos nodes setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/talos-nodes/) installs it, its disks wiped and its TPM enrollment redone; no node rejoins with its old disk.
- **New Talos secrets:** a new bundle is generated, never the one in Bitwarden, since the attacker may hold it. The new bundle replaces `rl-onprem - Talos secrets bundle, part <n> of <total>` in Bitwarden, the old items renamed with `(retired v<n>)` after the subject as the naming standard sets, and is imported into OpenTofu's state in place of the old one, as `russetleaf-infra`'s `envs/onprem` README describes for the first import. The new `rl-onprem - talosconfig` and `rl-onprem - break-glass kubeconfig` follow from it.
- **Each new Bitwarden item is checked** right after it is saved, by the account sign-in guide's [check of a new Bitwarden item](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/account-sign-in/#checking-a-new-bitwarden-item), with the CLI checked and unlocked as in stage 2. **Found:** for each part, with `<n>` and `<total>` its numbers:

    ```bash
    n='rl-onprem - Talos secrets bundle, part <n> of <total>'
    bw sync
    bw list items --search "${n}" | jq -r --arg n "${n}" '[.[] | select(.name == $n)] | "\(length) item(s) named \($n)", (.[] | "notes: \(if (.notes // "") == "" then "empty" else "set" end)")'
    ```

    Expected: `1 item(s) named rl-onprem - Talos secrets bundle, part <n> of <total>` and `notes: set` for each part. **Works:** the parts, read back from Bitwarden and joined in order, are compared byte for byte with the generated file (kept in `/dev/shm` until this check passes, then deleted), with `<total>` the number of parts and `<file>` the generated bundle's path:

    ```bash
    for i in $(seq 1 <total>); do
      n="rl-onprem - Talos secrets bundle, part ${i} of <total>"
      bw list items --search "${n}" | jq -j --arg n "${n}" '.[] | select(.name == $n) | .notes'
    done | cmp -s - <file> && echo "Bundle matches" || echo "Bundle DIFFERS"
    ```

    Expected: `Bundle matches`. On `Bundle DIFFERS`, fix the part that differs before the file is deleted; whether the notes keep the file's last newline is confirmed at the tabletop. The talosconfig and the break-glass kubeconfig are checked the same way (found, then the note compared byte for byte with the file in use), and each also **works** when `talosctl -n <node IP> version` or `kubectl get nodes` succeeds with the copy read from Bitwarden.
- **No etcd snapshot is restored:** the cluster's objects come from `russetleaf-gitops` through Argo CD, after the repository check in stage 6.
- **The internal CA:** a new root ("A new root" in the disaster recovery plan), since the old root's key was in the cluster.

**5. Restore data from before the compromise.** The database comes from the newest backup in `rl-onprem-db-backups-9qod2kqx` taken before the time recorded in check 2, by the disaster recovery plan's data stage; if the compromise is older than that bucket's backups reach, from the monthly copies in the Backup account. Then, as that stage says: re-apply the erasure log (step 5.12; **Pending**: the re-apply command is not built yet, so until it is, each logged subject is erased by hand as the data-subject request runbook does), run the rotation job ([`platform/secret-rotation/README.md`](../../platform/secret-rotation/README.md), "Running it by hand"), flush the object cache, and check the media bucket for objects changed since that time.

**6. Check the repositories and images for tampering,** before Argo CD syncs from them:

- Every commit on `main` of each repository since the time in check 2 is signed by a known key and merged through a reviewed pull request (`git log --show-signature <commit before the compromise>..origin/main` shows `Good signature` from the operator's signing key, or GitHub's web-flow key for squash merges).
- The organization's audit log (GitHub, the organization's **Settings**, **Logs**, **Audit log**; only organization owners can open it, so the operator signs in to GitHub with the owner account, the Bitwarden item `GitHub personal - operator login`, and a touch of `yubikey-primary`) shows no change to rulesets, members, deploy keys, GitHub Apps or Actions secrets that the operator did not make.
- Every image digest the rebuilt cluster is to run passes [`supply-chain-compromise.md`](supply-chain-compromise.md)'s check 3 (the trusted signer, a commit before the compromise or after a reviewed fix).

Any finding here moves the incident into [`supply-chain-compromise.md`](supply-chain-compromise.md) before the rebuild goes on.

**7. Serve traffic again** only when every one of these holds, each posted in the thread:

1. Every node is reinstalled, and the cluster runs on the new Talos secrets (the old talosconfig is refused: `talosctl -n <node IP> version` with it fails its TLS check).
2. Argo CD shows every Application `Synced` and `Healthy` from a `main` that stage 6 checked, and check 1 and check 2 above show only what Git defines.
3. Every credential in stage 3 is replaced, each old one refused where the service allows trying it, and no use of any since the compromise is unexplained.
4. The database is restored from before the compromise, the erasure log re-applied, and the rotation job has run.
5. Falco, the audit alerts and the uptime check are running and reporting to Slack.

Then the token rotated in stage 2 goes back into service. The rebuild's apply of `envs/onprem` writes the tunnel's current token to the Secrets Manager secret `rl/onprem/cloudflared/tunnel-token`, from which the cluster's Secret `cloudflared-tunnel-token` is made. **PENDING decision 3 (applies only under option A)** ([step 7.14 spec](https://docs.russetleaf.dev/specs/phase-1/7.14-incident-runbooks/)): the comparison below needs the Bitwarden copy that stage 2's item 2 makes, so until decision 3 is answered A, skip it and its **Expected**, and go on from "Then reconnect the nodes' cables" below. The Bitwarden item, checked in stage 2, must still equal that secret, compared without printing either (signed in to AWS with `aws sso login --sso-session russetleaf`: the AWS access portal opens in the browser, asking for the IAM Identity Center user `<name>@russetleaf.dev`, its password from the Bitwarden item `AWS Identity Center russetleaf - operator login`, and a touch of `yubikey-primary`; then the profile `rl-onprem-admin`, the `admin` permission set in `russetleaf-onprem`):

```bash
n='Cloudflare russetleaf - rl-onprem tunnel token'
cmp -s <(bw list items --search "${n}" | jq -j --arg n "${n}" '.[] | select(.name == $n) | .login.password') \
  <(aws secretsmanager get-secret-value --profile rl-onprem-admin --secret-id rl/onprem/cloudflared/tunnel-token --query SecretString --output text | tr -d '\n') \
  && echo "Token matches" || echo "Token DIFFERS"
```

Expected: `Token matches`. On `Token DIFFERS`, the tunnel was rotated again after stage 2: rotate it once more as in stage 2, save the new value in the same item, and apply `envs/onprem` again. Then reconnect the nodes' cables, check that `kubectl -n cloudflared get pods` shows both replicas `Running`, and check `https://russetleaf.dev` from outside.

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
