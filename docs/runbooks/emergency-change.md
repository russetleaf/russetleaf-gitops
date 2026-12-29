# Runbook: emergency change outside GitOps

- **Alert:** none: a situation, used only inside a declared SEV1
- **Severity:** SEV1 only
- **Components:** Argo CD (the root Application `root` and the affected Application), the cluster's API server, the audit alerts of step 4.6
- **Related decisions:** [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/) (this rule), [ADR 1063](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1063-change-management/) (change paths), [ADR 1033](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1033-identity-and-access/) (the `platform-admin` role)

> [!WARNING]
> **Draft until rehearsed.** Written on 2026-12-29 in Phase 1 [step 7.14](https://docs.russetleaf.dev/specs/phase-1/7.14-incident-runbooks/). The verifier checks its commands before it is followed, and the staging drill of step 7.14 rehearses it; until then, read each command against its **Expected** before running it.

## Summary

The one sanctioned way to change the cluster outside Git, from [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/): only in a SEV1, and only when GitHub or Argo CD is down, or the Git path is too slow to contain an attack. Auto-sync is turned off on `root` and the affected Application so that self-heal does not revert the change, the change is made as `platform-admin` with every command posted in the incident thread, and within 24 hours a pull request records the change in Git or reverts it, after which auto-sync is turned back on.

## Symptoms

- A SEV1 is declared in `#rl-critical` ([`incident-response.md`](incident-response.md)), and its stabilize stage needs a change in the cluster (scale a Deployment to zero, delete a rogue workload, apply a network policy, change a Kyverno policy).
- And one of: [GitHub's status page](https://www.githubstatus.com/) shows an outage of Git operations; Argo CD cannot sync (its pods are not running, or every sync fails); or a pull request, its checks and the sync would take longer than the attack allows.

Anything less (a SEV2, an outage that can wait, a change that can go through a pull request in time) uses the normal path, a pull request to this repository.

## Impact

While the change is outside Git, the cluster differs from this repository: `ArgoCDAppOutOfSync` fires for `root` and for the affected Application and keeps firing until the reconciling pull request merges, and nothing reverts a further manual change on those two Applications. The rule limits the window to 24 hours.

## Checks

Commands run from the workstation. Each block changes nothing. Post each command and its result in the incident thread.

**1. The tunnel and the sign-in.** Bring up the WireGuard tunnel and confirm who `kubectl` acts as:

```bash
nmcli connection up rl-onprem-vpn
kubectl auth whoami
kubectl config current-context
```

Expected: `Connection successfully activated`; `kubectl auth whoami` shows the operator's Google address as `Username` and, among `Groups`, `oidc:russetleaf-platform-admin@russetleaf.dev` (the `platform-admin` role); the context is `rl-onprem`. Staging runs on the same cluster, in `wordpress-staging`, so a drill names that namespace in every command. The first `kubectl` command after a while opens the browser for the Google sign-in (Dex): Google asks, in order, for the Workspace account's password (`<name>@russetleaf.dev`, from the Bitwarden item `Google Workspace russetleaf - operator login`), then a touch of `yubikey-primary` with its FIDO2 PIN (Bitwarden item `YubiKeys - PINs`); a browser already signed in to Google asks for neither. If the sign-in fails because Dex, Google or Cloudflare Access is down, follow the lost-access runbook (`lost-access.md`, step 4.7) to use break-glass first, and say so in the thread.

**2. The condition for using this runbook.** Check that the Git path really is unavailable or too slow:

```bash
curl -s https://www.githubstatus.com/api/v2/status.json | jq -r '.status.description'
kubectl -n argocd get pods
```

Expected: either the status is not `All Systems Operational` (an outage) or an Argo CD pod is not `Running`, or the operator judges that a pull request would be too slow for this attack. Post which of the three applies in the thread. If none does, stop and open a pull request instead.

**3. The Applications' current state.** Set the context's namespace once, since `argocd ... --core` reads Argo CD's objects in it, then read the two Applications:

```bash
kubectl config set-context --current --namespace=argocd
argocd app get root --core
argocd app get <name> --core
kubectl -n argocd get applications root <name> \
  -o custom-columns='NAME:.metadata.name,SYNC:.status.sync.status,AUTOMATED:.spec.syncPolicy.automated'
```

Replace `<name>` with the affected Application (`argocd app list --core` lists them). Expected: both `Synced` and `Healthy` (or the failure the incident is about); `AUTOMATED` shows `map[prune:true selfHeal:true]` (or the Application's own settings from `bootstrap/onprem/<name>.yaml`; `cilium` has none, since it syncs only by hand). Post the output in the thread: it is the state that step 5 below restores.

## Likely causes

The situations [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/) names:

- An attack in progress that a pull request cannot contain in time (a compromised workload to scale down, a network path to close).
- GitHub down, so no pull request can be merged and Argo CD cannot fetch.
- Argo CD broken (its pods crash, or every sync fails), so a merged change does not reach the cluster.

## Fixes

Every fix here is a **command** outside Git, with **high** risk: it changes production without review. Each is **reversible** by the reconciling pull request.

**1. Turn off auto-sync, root first.** The root Application manages every other Application, its own included, so its self-heal would restore a child's policy; it goes first:

```bash
argocd app set root --sync-policy manual --core
argocd app set <name> --sync-policy manual --core
kubectl -n argocd get applications root <name> \
  -o custom-columns='NAME:.metadata.name,AUTOMATED:.spec.syncPolicy.automated'
```

Expected: no output from the two `set` commands; then both rows with `AUTOMATED` `<none>`. Post `Auto-sync off: root, <name>` in the thread with the time.

**2. Make the change as `platform-admin`.** Write the command or manifest first, post it in the thread, then run it. For a manifest, show the difference before applying it:

```bash
kubectl diff -f <file>
```

Expected: the difference the change intends, and nothing else. Then:

```bash
kubectl apply -f <file>
```

Expected: each object `configured` or `created`. For a single command (`kubectl -n <namespace> scale deployment/<name> --replicas=0`, `kubectl -n <namespace> delete <kind> <name>`), post it, run it, and post its output. Keep the files in `~/.local/state/russetleaf/emergency/<YYYY-MM-DD>/` until the pull request uses them.

**3. Acknowledge the alerts the change raises,** each in the thread as expected:

- `KubeWorkloadCreatedOutsideArgoCD` (a Pod or workload created) or `KubeRBACChangedOutsideArgoCD` (a Role, ClusterRole or binding changed), in `#rl-security`, within a few minutes, naming the operator's user. These exist once step 4.6's audit rules are in.
- `ArgoCDAppOutOfSync` in `#rl-onprem-alerts`, after 15 minutes, for both `root` (whose own Application now differs from Git) and `<name>`. It keeps firing until step 4 below is done, on purpose.

Check that the change contained the harm the way the incident needs (the workload gone, the traffic stopped), and post the result.

**4. Within 24 hours, the reconciling pull request.** Open a pull request to this repository from the template, with **Type** `emergency` and the link to the incident thread, that either records the change (the same manifests, in their component's folder) or reverts it. If GitHub is still down, the clock keeps running: post in the thread every few hours that the reconciliation waits on GitHub, and open the pull request as soon as it is back. Once it merges:

```bash
argocd app diff <name> --core
```

Expected: when the pull request records the change, no difference (the cluster already matches Git); when it reverts the change, the difference the revert will apply, which the next step's sync applies.

**5. Turn auto-sync back on, root first,** to the settings that check 3 recorded and `bootstrap/onprem/root.yaml` holds:

```bash
argocd app set root --sync-policy automated --auto-prune --self-heal --core
argocd app sync root --core
argocd app get <name> --core
kubectl -n argocd get applications root <name> \
  -o custom-columns='NAME:.metadata.name,SYNC:.status.sync.status,AUTOMATED:.spec.syncPolicy.automated'
```

Expected: the `set` prints nothing; the sync of `root` ends with `Phase: Succeeded`, which restores every child Application's own definition from Git, `<name>`'s sync policy included; both rows show `Synced` and the same `AUTOMATED` value as in check 3. If `<name>` is still `OutOfSync` (a revert waiting), run `argocd app sync <name> --core` and check again. Within about 5 minutes `[RESOLVED] ArgoCDAppOutOfSync` appears for both. Post `Auto-sync on: root, <name>; reconciled by <pull request link>` in the thread.

## Escalation

- This runbook is part of a SEV1: the incident's own runbook continues once the change is made, and the incident closes only after step 5.
- Past 24 hours without the pull request (GitHub still down), record the delay and its reason in the thread; the postmortem covers it.
- A change the operator is unsure how to reverse is not made here: preserve evidence first ([ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/)) and contain with the narrowest change available (scale to zero rather than delete).

## Related

- [`incident-response.md`](incident-response.md): the process this runbook belongs to.
- [`ArgoCDAppOutOfSync.md`](ArgoCDAppOutOfSync.md): the alert that keeps the change from being forgotten.
- `KubeWorkloadCreatedOutsideArgoCD.md` and `KubeRBACChangedOutsideArgoCD.md` (step 4.6): the audit alerts the change raises.
- `lost-access.md` (step 4.7): break-glass, when the sign-in itself is down.
- Argo CD: [`argocd app set`](https://argo-cd.readthedocs.io/en/stable/user-guide/commands/argocd_app_set/) (`--sync-policy`, `--auto-prune`, `--self-heal`, `--core`), [`argocd app sync`](https://argo-cd.readthedocs.io/en/stable/user-guide/commands/argocd_app_sync/).
- The [runbook index](https://docs.russetleaf.dev/runbooks/).
