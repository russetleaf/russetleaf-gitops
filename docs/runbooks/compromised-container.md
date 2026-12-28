# Runbook: compromised container

> [!IMPORTANT]
> **Checked by the verifier three times; every pass's findings are applied. Not rehearsed: ready to drill once the step's decisions 1 to 8 are answered and the `forensics` component is deployed.** Drafted ahead of Phase 1 [step 7.13](https://docs.russetleaf.dev/specs/phase-1/7.13-compromised-container/) from the vendors' documentation, and corrected after the first passes of the verifier and the reviewer (2026-12-28); the commands run on nothing that exists yet (the toolkit image, the evidence bucket, the two permission sets, and the `forensics` component itself, which is not deployed until the step's deploy pull request: `platform/forensics/README.md`). The step's drill in staging checks every command and fixes this runbook where it is wrong. Several names wait on decisions of the step's spec and are marked where they appear: the label key `rl/quarantine` (decision 2), the policy `quarantine` and its folder (decision 3), the AWS CLI profiles (decision 4), the evidence prefix `rl-onprem-incident-` (decision 5); so do the upload permission set's KMS actions (decision 6), the gVisor capture's write to the host (decision 7) and the Talos role used (decision 8). The parts left for other steps are listed in [Left for other steps](#left-for-other-steps).

> [!NOTE]
> The commands and click paths come from each vendor's documentation, checked on the dates in [References](#references). Vendors change their tools and consoles without notice, and their own documentation can lag behind. Where a command's output or a screen differs, follow what it shows, and correct this runbook afterwards.

- **Alert:** none of its own; a Falco alert in a workload, an audit alert (`KubeExecIntoProdPod`, `KubeWorkloadCreatedOutsideArgoCD`, `KubeUnexpectedSecretRead`, `KubeTokenSecretCreated`, `KubeRBACChangedOutsideArgoCD`), a GuardDuty finding, a Hubble DNS record of an unknown domain, or the operator's judgment, when it points at a container
- **Severity:** critical (SEV1 or SEV2)
- **Components:** the suspect pod and its node, Argo CD, Cilium, the toolkit pod in `forensics`, Loki, the evidence bucket in the Log Archive account
- **Related decisions:** [ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/) (this procedure), [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/) (incident response), [ADR 1033](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1033-identity-and-access/) (cluster access), [ADR 1009](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1009-gvisor-sandboxing/) (gVisor), [ADR 1036](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1036-compliance-frameworks-and-privacy/) (personal data in evidence)

## Summary

A container may be running an attacker's code. Deleting or restarting its pod would lose its memory, its processes and the files written to it, and the platform's own automation (Argo CD's self-heal, a rollout) would do the same. This runbook keeps the evidence first, in [ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/)'s order: **freeze** the automation, **contain** the pod without killing it, **capture** its memory, network state, processes and files with the toolkit pod on the same node, **export** the logs before they expire, **upload** everything with its SHA-256 hashes to the evidence bucket, and only then **hand off** and clean up. The site keeps serving from a clean replacement pod throughout. Aim: under 30 minutes from the alert to the last upload.

## Symptoms

- A Falco alert in `#rl-security` naming a pod: a shell in a WordPress container, a write under the code tree the image serves, or a process outside the workload's allow-list ([ADR 1015](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1015-process-allow-listing/)).
- An audit alert in `#rl-security` that an identity other than Argo CD or the expected controllers ran `exec` in a production pod, created a workload, read an unexpected Secret, created a token, or changed RBAC, where the trail leads to a pod's service account.
- A GuardDuty finding about the on-premises cluster's AWS identities used in an unexpected way, where the identity is one a pod holds (External Secrets' key, the database backups' key).
- In Hubble's DNS records, a pod resolving a domain it has no reason to know.

## Impact

A confirmed compromise is **SEV1**: personal data may be exposed (commenters' email addresses, session cookies), and any Secret the pod could read is treated as leaked. A signal still being checked is **SEV2** until the checks below settle it ([`incident-response.md`](incident-response.md)). While the procedure runs, the suspect pod is cut off from the network and the node is cordoned: the site serves from the other replicas and the replacement pod, and nothing new is scheduled on that node.

## Checks

Commands run from the workstation, in the `russetleaf-infra` clone (`~/GitHub/russetleaf-infra`), whose `.mise.toml` pins `kubectl`, `talosctl` and the AWS CLI. Every block below starts by moving there and loading the incident's variables from `~/.local/state/russetleaf/forensics/`, so it can be pasted on its own. Steps 1 to 3 change nothing; step 4 is the first change (joining `platform-admin`).

1. **Declare the incident** as [`incident-response.md`](incident-response.md) describes: a new message in `#rl-critical`, `SEV<n> declared <time, New York>: possible compromised container <namespace>/<pod>.`, with `Following: compromised-container.md`. Record each step's result in its thread, with the time. **Expected:** the message posted in `#rl-critical`, with its thread open for the steps below.
2. **The WireGuard tunnel** to the on-premises network:

    ```bash
    nmcli connection up rl-onprem-vpn
    ```

    **Expected:** `Connection successfully activated`. What it prints when the tunnel is already up is not documented; the screen decides, and an error that names the connection as active is also fine.

3. **The workstation's tools and the AWS sign-in,** read-only, so a missing piece is found now rather than at step 4 or 6:

    ```bash
    {
      cd ~/GitHub/russetleaf-infra
      for t in kubectl talosctl aws logcli tcpdump jq direnv tofu bw; do command -v "${t}" > /dev/null && echo "${t}: found" || echo "${t}: MISSING"; done
      for pr in rl-logs-forensic-upload rl-logs-forensic-read rl-shared-admin; do
        arn="$(aws sts get-caller-identity --profile "${pr}" --query Arn --output text 2> /dev/null)"
        echo "${pr}: ${arn:-NO SESSION}"
      done
      direnv exec envs/security sh -c '[ -n "${TF_VAR_state_passphrase}" ]' > /dev/null 2>&1 && echo "envs/security: state passphrase set" || echo "envs/security: passphrase NOT SET"
    }
    ```

    **Expected:** every tool `found`; `rl-logs-forensic-upload:` an ARN containing `AWSReservedSSO_forensic-upload_`, the permission set `forensic-upload` in the **Log Archive** account, used for the upload in step 6; `rl-logs-forensic-read:` an ARN containing `AWSReservedSSO_forensic-read_`, the permission set `forensic-read` in the **Log Archive** account, used for the reader's check after the upload in step 6; `rl-shared-admin:` an ARN containing `AWSReservedSSO_admin_`, the permission set `admin` in the **Shared Services** account, whose session `envs/security`'s `.envrc` uses to read the state passphrase for step 6's `tofu output`; and `envs/security: state passphrase set`. `passphrase NOT SET` means either `direnv allow envs/security` has not been given in this clone (run it, then this block again) or the `rl-shared-admin` session has expired (`NO SESSION` above). `tcpdump` builds the packet filter in step 4 (`sudo apt install tcpdump` if missing; `sudo` asks for the workstation login password, from the Bitwarden item `rl-onprem-ws01 - login`). `NO SESSION` for any profile means the AWS session has expired (one sign-in covers all three, since they share the SSO session `russetleaf`): sign in with this block on its own, since it prompts, and is not logged:

    ```bash
    aws sso login --sso-session russetleaf
    ```

    It opens the AWS access portal, `https://russetleaf.awsapps.com/start`, which asks, in the order it shows them, for the IAM Identity Center user's name and its password, both in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a touch of a YubiKey, its MFA device. If an approval screen follows for a client whose name begins with `botocore-client-` (AWS: "On the approval screen, the client name begins with `botocore-client-`"), select the button on that screen that allows the access; AWS does not document its label or position, so recognize it as the one that grants the client access, not the one that denies it, and the drill records its label and where it sits so this step can name it. **Expected:** `Successfully logged into Start URL: https://russetleaf.awsapps.com/start`. Then run the block above again. The profile names are pending decision 4 of the step's spec.

4. **The cluster identity, as `platform-admin`.** The daily kubeconfig signs in through kubelogin to Dex, which signs in with Google on russetleaf.dev and gives the operator the `operator` role only ([step 4.7](https://docs.russetleaf.dev/specs/phase-1/4.7-cluster-access/)). Labeling pods, patching Argo CD's Applications, cordoning a node and creating the toolkit pod all need `platform-admin`, which the operator reaches by joining its Google Workspace group for the incident (step 4.7, decision 3B). First check, read-only, whether the daily account already holds it:

    ```bash
    { cd ~/GitHub/russetleaf-infra && kubectl auth whoami; }
    ```

    **Expected:** `oidc:<name>@russetleaf.dev` and its groups. If they already include `oidc:russetleaf-platform-admin@russetleaf.dev`, skip sub-steps 1 to 3 below and record in the thread that the membership was already in place. If the browser opens for a Google sign-in, Dex's token has expired: choose the daily account `<name>@russetleaf.dev`; Google asks for its password, from the Bitwarden item `Google Workspace russetleaf - operator login`, then a touch of a YubiKey. The same sign-in can appear at any later `kubectl` command once Dex's one-hour token expires during the incident; answer it the same way and run the block again.

    1. In a browser, open the Google Admin console, `https://admin.google.com`, and sign in as the admin-only account `<name>-admin@russetleaf.dev`: the sign-in page asks for the account's password, from the Bitwarden item `Google Workspace russetleaf - super admin login`, then a touch of a YubiKey.
    2. Go to **Menu → Directory → Groups**, select the group's name `russetleaf-platform-admin@russetleaf.dev`, then **Members**. Select **Add members**, enter the first few characters of the operator's daily account `<name>@russetleaf.dev` and choose it, then select **Add To Group**. **Expected:** the daily account is listed among the members, with the role **Member**.
    3. Clear kubelogin's cached token, so the next command signs in again and receives the new group, and check the identity:

        ```bash
        { cd ~/GitHub/russetleaf-infra && kubectl oidc-login clean && kubectl auth whoami; }
        ```

        The browser opens Google sign-in through Dex: choose the daily account `<name>@russetleaf.dev`; Google asks for its password, from the Bitwarden item `Google Workspace russetleaf - operator login`, then a touch of a YubiKey. **Expected:** `Deleted the token cache at …`, then `kubectl auth whoami` showing `oidc:<name>@russetleaf.dev` and, among its groups, `oidc:russetleaf-platform-admin@russetleaf.dev`. A group that is missing means the membership has not reached Dex yet: wait a minute and run the block again. Step 4.7 pins kubelogin in the docs repo's `.mise.toml`; if `kubectl oidc-login` is not found from the infra clone, run the block from `~/GitHub/russetleaf-docs` instead (to be settled by the drill).

    **If Dex or Google sign-in is down,** use the break-glass kubeconfig instead, which raises `KubeBreakGlassAdminUsed` in `#rl-security` and `#rl-critical` (expected; say so in the thread). First check the Bitwarden CLI in this terminal:

    ```bash
    {
      export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
      [ "$(bw status | jq -r .status)" = unlocked ] && echo "Bitwarden unlocked" || echo "Bitwarden LOCKED"
      [ "$(bw status | jq -r '(.userEmail // "") | endswith("@russetleaf.dev")')" = true ] && echo "project vault: yes" || echo "project vault: NO"
    }
    ```

    `project vault: NO` means this data folder is not signed in to the project's account. Sign the CLI in with the account's personal API key, kept only in the break-glass kit (the account sign-in guide's Bitwarden entry), in a block of its own, not logged, since `bw login --apikey` prompts for `client_id:` and then `client_secret:` (the prompts in the CLI's `apps/cli/src/auth/commands/login.command.ts`), both read from the kit:

    ```bash
    export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
    bw login --apikey
    ```

    **Expected:** `You are logged in!`; then run the check block above again, which prints `project vault: yes` and `Bitwarden LOCKED`. Only if it prints `Bitwarden LOCKED`, unlock it in a block of its own, since `bw unlock` asks for `Master password:` (the prompt in the CLI's `apps/cli/src/utils.ts`; the screen shows it with its own styling; the CLI's `unlock.command.ts` tries a biometric unlock first when one is set up, so the screen may differ): the Bitwarden master password of the project's account, typed from memory:

    ```bash
    export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
    export BW_SESSION="$(bw unlock --raw)"
    ```

    Then write the kubeconfig to memory-backed storage, readable only by the operator, and record it for every later block:

    ```bash
    {
      export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
      d="${HOME}/.local/state/russetleaf/forensics"
      mkdir -p "${d}" && chmod 700 "${d}"
      umask 077
      bw sync
      bw get notes 'rl-onprem - break-glass kubeconfig' > /dev/shm/rl-forensics-kubeconfig
      [ -s /dev/shm/rl-forensics-kubeconfig ] && echo "kubeconfig written" || echo "kubeconfig EMPTY"
      echo 'export KUBECONFIG=/dev/shm/rl-forensics-kubeconfig' > "${d}/access.env"
      cd ~/GitHub/russetleaf-infra && KUBECONFIG=/dev/shm/rl-forensics-kubeconfig kubectl auth whoami
    }
    ```

    **Expected:** `Syncing complete.`, `kubeconfig written`, and `kubectl auth whoami` showing the user `admin` in the group `system:masters`. The file is deleted in [Fixes, step 8](#step-8-clean-up-and-turn-the-automation-back-on).

5. **Record the incident's facts.** Each `read` prompts, so this block is pasted on its own; it asks for the suspect pod's namespace and name (from the alert) and the alert's time in UTC:

    ```bash
    read -r -p 'Namespace of the suspect pod: ' rl_ns
    read -r -p 'Name of the suspect pod: ' rl_pod
    read -r -p 'Time of the alert, UTC (YYYY-MM-DDTHH:MM:SSZ): ' rl_alert
    ```

    Then, in one block, find the pod's node and the Argo CD Applications that deploy to its namespace, create the incident's folder, and write the variables every later block loads. The evidence prefix `rl-onprem-incident-` is pending decision 5 of the step's spec.

    ```bash
    {
      cd ~/GitHub/russetleaf-infra
      d="${HOME}/.local/state/russetleaf/forensics"
      mkdir -p "${d}" && chmod 700 "${d}"
      touch "${d}/access.env"
      . "${d}/access.env"
      node="$(kubectl -n "${rl_ns}" get pod "${rl_pod}" -o jsonpath='{.spec.nodeName}' 2>/dev/null)"
      if [ -z "${node}" ]; then
        echo "STOP: pod ${rl_ns}/${rl_pod} not found; run the read block again"
      else
        ip="$(kubectl get node "${node}" -o jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}')"
        apps="$(kubectl -n argocd get applications -o json |
          jq -r --arg ns "${rl_ns}" '[.items[] | select(.spec.destination.namespace == $ns) | .metadata.name] | join(" ")')"
        id="rl-onprem-incident-$(date -u +%Y%m%dT%H%M%SZ)"
        mkdir -p "${d}/${id}" && chmod 700 "${d}/${id}"
        {
          echo ". '${d}/access.env'"
          echo "export RL_INCIDENT='${id}'"
          echo "export RL_EVIDENCE='${d}/${id}'"
          echo "export RL_NS='${rl_ns}'"
          echo "export RL_POD='${rl_pod}'"
          echo "export RL_ALERT='${rl_alert}'"
          echo "export RL_NODE='${node}'"
          echo "export RL_NODE_IP='${ip}'"
          echo "export RL_APPS='${apps}'"
        } > "${d}/current.env"
        {
          echo "Incident ${id}"
          echo "Suspect pod: ${rl_ns}/${rl_pod} on ${node} (${ip}); alert at ${rl_alert}"
          echo "Collected by: $(kubectl auth whoami -o jsonpath='{.status.userInfo.username}') from $(hostname) ($(uname -srm))"
          echo "Started: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
          echo
          echo "Timeline (UTC; one line per action, as it happens):"
        } > "${d}/${id}/notes.txt"
        cat "${d}/current.env"
      fi
    }
    ```

    **Expected:** the variables printed, with a node name `rl-onprem-cp0<n>`, its address, and the Applications of that namespace (in `wordpress`: `mariadb`, `secret-rotation`, `valkey`, `wordpress`). `STOP` means the namespace or pod was mistyped: run the `read` block again. The `if` keeps the terminal open, since this block runs in the operator's own shell when pasted from here. From here on, keep the timeline in `notes.txt`, one line per action, alongside the incident thread; open it in a block of its own, not logged, since `vim` takes the terminal:

    ```bash
    ( . "${HOME}/.local/state/russetleaf/forensics/current.env" && vim "${RL_EVIDENCE}/notes.txt" )
    ```

6. **The prepared ground,** read-only: that the quarantine policy and the `forensics` namespace exist and are synced, that no toolkit pod is left from an earlier use, that the node is not already cordoned for another reason, how much space the node's `/var` has, and that the `russetleaf-gitops` clone holds the current `main` (step 3 reads the manifest of the toolkit from it). The fetch connects to GitHub over SSH and asks for a touch of a YubiKey, unless a connection is already open.

    ```bash
    {
      . "${HOME}/.local/state/russetleaf/forensics/current.env"
      cd ~/GitHub/russetleaf-infra
      kubectl get ciliumclusterwidenetworkpolicy quarantine -o name
      kubectl get namespace forensics -o jsonpath='{.metadata.name} {.metadata.labels.pod-security\.kubernetes\.io/enforce}{"\n"}'
      kubectl -n argocd get application forensics -o jsonpath='{.metadata.name} {.status.sync.status} {.status.health.status}{"\n"}'
      kubectl -n forensics get pods --no-headers 2>&1 | grep -c forensics-toolkit
      kubectl get node "${RL_NODE}" -o jsonpath='unschedulable={.spec.unschedulable}{"\n"}'
      echo "${RL_NODE} /var: $(kubectl get --raw "/api/v1/nodes/${RL_NODE}/proxy/stats/summary" | jq -r '.node.fs | "\(.availableBytes / 1073741824 | floor) GiB free of \(.capacityBytes / 1073741824 | floor) GiB"')"
      git -C ~/GitHub/russetleaf-gitops fetch --quiet origin main && git -C ~/GitHub/russetleaf-gitops log -1 --format='origin/main %h %s' origin/main
    }
    ```

    **Expected:** `ciliumclusterwidenetworkpolicy.cilium.io/quarantine`, `forensics privileged`, `forensics Synced Healthy`, `0` (no toolkit pod left), `unschedulable=` (empty: not cordoned), the free space on the node's `/var` (at least 30 GiB for a WordPress pod's capture; record it), and the latest commit of `origin/main`. A missing policy or namespace means the `forensics` component is not deployed (step 7.13's deploy pull request): this runbook cannot be followed as written; stop, record it in the thread, and escalate as [Escalation](#escalation) describes. A leftover toolkit pod is deleted first with `kubectl -n forensics delete pod forensics-toolkit` after its use is checked in the thread. `unschedulable=true` means the node was already cordoned: record why in the thread, since step 8 would otherwise make it schedulable again. Less than 30 GiB free: capture one container at a time in step 4, copying each out before the next.

7. **Decide the path:**

    ```bash
    { . "${HOME}/.local/state/russetleaf/forensics/current.env" && cd ~/GitHub/russetleaf-infra && kubectl -n "${RL_NS}" get pod "${RL_POD}" -o jsonpath='runtimeClassName={.spec.runtimeClassName}{"\n"}'; }
    ```

    - `runtimeClassName=gvisor`: follow Fixes, steps 1 to 3, then [the gVisor capture](#gvisor-pods) instead of step 4's first capture block, then steps 5 to 8;
    - the node itself may be compromised (a container escape: a process outside every container, a changed node file, an alert about the node): follow every step, then [the node section](#a-suspected-node-compromise) before step 8;
    - otherwise (`runtimeClassName=` empty), every step in order.

## Likely causes

- A vulnerable WordPress plugin or theme, or WordPress itself, exploited through the site.
- A stolen administrator session or password used to upload code (a plugin, a theme edit).
- A compromised image or dependency (then also the supply-chain compromise runbook, `supply-chain-compromise.md`, step 7.14).
- A false alarm: a person's own `kubectl exec`, a test, or an allow-list missing a legitimate process. The capture is still taken; it costs minutes and settles the question.

## Fixes

Every step is a **command** that changes the cluster outside Git, which is expected in this procedure ([ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/)); post each in the incident thread. Step 8 returns the cluster to what Git holds.

### Step 1: Freeze the automation

Turn off automated sync, and with it self-heal, on the root Application first, then on every Application of the pod's namespace: the root Application would otherwise restore the others' sync policies from Git, and their self-heal would undo the quarantine label and the changed selector. The patch removes the `automated` field, which leaves the Application at Argo CD's default, manual sync; Argo CD's auto-sync page documents `automated.enabled` true or false instead, and not the removal, so the result is checked in the block itself. **Risk:** low; Git changes are not applied until step 8. **Reversible:** yes (step 8).

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  for a in root ${RL_APPS}; do
    kubectl -n argocd patch application "${a}" --type merge -p '{"spec":{"syncPolicy":{"automated":null}}}'
  done
  kubectl -n argocd get applications root ${RL_APPS} -o custom-columns='NAME:.metadata.name,AUTOMATED:.spec.syncPolicy.automated'
  echo "$(date -u +%H:%M:%SZ) automated sync off: root ${RL_APPS}" >> "${RL_EVIDENCE}/notes.txt"
}
```

**Expected:** `application.argoproj.io/<name> patched` for each, then every row with `AUTOMATED` `<none>`.

**Staging:** the `staging-test` workflow deletes both staging Applications with cascade at the end of every run, which would delete the quarantined pod. When the suspect pod is in `wordpress-staging`, cancel any running `staging-test` run and dispatch none until step 8; the commands are added once steps 5.5 and 5.6 have built the workflow (see [Left for other steps](#left-for-other-steps)).

### Step 2: Contain the pod without killing it

Label the pod for the quarantine policy (`CiliumClusterwideNetworkPolicy` `quarantine`, in `platform/forensics/`; the label key and the policy's name and folder are pending decisions 2 and 3 of the step's spec), which denies all its traffic except the kubelet's probes from its own node; remove one label that both its ReplicaSet and its Service select on, so the ReplicaSet starts a clean replacement ("You can remove Pods from a ReplicaSet by changing their labels") and the Service stops sending it requests ("The controller for that Service continuously scans for Pods that match its selector, and then makes any necessary updates to the set of EndpointSlices for the Service"); and cordon the node, without draining it. **Risk:** low; the replacement serves while the pod is cut off. **Reversible:** yes, but the pod is deleted in step 8 rather than returned to service.

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  kubectl -n "${RL_NS}" label pod "${RL_POD}" rl/quarantine=true
  rs="$(kubectl -n "${RL_NS}" get pod "${RL_POD}" -o jsonpath='{.metadata.ownerReferences[?(@.kind=="ReplicaSet")].name}')"
  if [ -n "${rs}" ]; then
    key="$(jq -rn \
      --argjson pod "$(kubectl -n "${RL_NS}" get pod "${RL_POD}" -o json)" \
      --argjson rs "$(kubectl -n "${RL_NS}" get replicaset "${rs}" -o json)" \
      --argjson svcs "$(kubectl -n "${RL_NS}" get services -o json)" '
      $pod.metadata.labels as $pl
      | ([$svcs.items[] | .spec.selector // {} | select(length > 0)
          | select(to_entries | all(.value == $pl[.key])) | keys[]] | unique) as $svckeys
      | ($rs.spec.selector.matchLabels | keys - ["pod-template-hash", "rollouts-pod-template-hash"]) as $rskeys
      | ([$rskeys[] | select(IN($svckeys[]))] | .[0]) // ($rskeys[0] // empty)')"
    if [ -n "${key}" ]; then
      kubectl -n "${RL_NS}" label pod "${RL_POD}" "${key}-"
      echo "$(date -u +%H:%M:%SZ) quarantined; removed selector label ${key} (ReplicaSet ${rs})" >> "${RL_EVIDENCE}/notes.txt"
    else
      echo "No selector label found to remove: record it in the thread"
    fi
  else
    echo "No ReplicaSet owns the pod: it is not replaced; record its owner in the thread"
    kubectl -n "${RL_NS}" get pod "${RL_POD}" -o jsonpath='{.metadata.ownerReferences}'; echo
  fi
  kubectl cordon "${RL_NODE}"
  echo "$(date -u +%H:%M:%SZ) cordoned ${RL_NODE}" >> "${RL_EVIDENCE}/notes.txt"
  sleep 10
  echo "EndpointSlice entries for the pod: $(kubectl -n "${RL_NS}" get endpointslices -o json | jq --arg p "${RL_POD}" '[.items[].endpoints[]? | select(.targetRef.name == $p)] | length')"
  kubectl -n "${RL_NS}" get pods -o wide
}
```

**Expected:** `pod/<pod> labeled` twice, `node/<node> cordoned`, `EndpointSlice entries for the pod: 0` (no Service sends it requests any more), and, within a minute when the block's last line is run again, a new pod `Running` on another node beside the suspect one, which keeps running. The label removed is one both the ReplicaSet's and a Service's selector use (for a Helm chart's pods, usually `app.kubernetes.io/instance`). A count above `0` means the label removed was not one the Service selects: remove that Service's other selector labels from the pod the same way and record it in the thread.

Then check the quarantine and the probes, from the Cilium agent on the pod's node (Hubble's view is per node):

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  agent="$(kubectl -n kube-system get pods -l k8s-app=cilium --field-selector "spec.nodeName=${RL_NODE}" -o name)"
  kubectl -n kube-system exec "${agent}" -c cilium-agent -- hubble observe --pod "${RL_NS}/${RL_POD}" --verdict DROPPED --last 20
  kubectl -n "${RL_NS}" get pod "${RL_POD}" -o jsonpath='{range .status.containerStatuses[*]}{.name}{" restarts="}{.restartCount}{" ready="}{.ready}{"\n"}{end}'
  kubectl -n "${RL_NS}" get pod "${RL_POD}" -o jsonpath='{range .spec.containers[*]}{.name}{" liveness="}{.livenessProbe}{"\n"}{end}'
}
```

**Expected:** any flows to or from the pod shown as `DROPPED` (none if it has not tried to connect yet), each container's `restarts` unchanged from before the label and `ready` `true` or `false` (a readiness probe that needs the network may fail, which is harmless), and the liveness probe settings. Note each container's `failureThreshold` × `periodSeconds` in the timeline: a memory capture in step 4 that pauses a process longer than that can fail the probe and restart the container, so capture the process the probe checks first and quickly. A `restarts` count that rises means the quarantine drops the probes: record it, and capture at once.

### Step 3: Start the toolkit pod on the node

The toolkit pod (`platform/forensics/toolkit/toolkit-pod.yaml` in this repository) runs the signed image `ghcr.io/russetleaf/rl-forensics`, pinned by digest, on the suspect pod's node with the host's process namespace, a privileged container and `/var` from the host mounted read-only; Kyverno admits it only in `forensics` and only with that digest. The mount is read-only, the pod is not: as a privileged container with the host's process namespace it is root on the node. Creating it raises `KubeWorkloadCreatedOutsideArgoCD` in `#rl-security`, which is expected: say so in the thread. **Risk:** low. **Reversible:** yes (deleted in step 8). The manifest is read from `origin/main`, which Checks, step 6 fetched.

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  git -C ~/GitHub/russetleaf-gitops show origin/main:platform/forensics/toolkit/toolkit-pod.yaml |
    sed "s/NODE_NAME/${RL_NODE}/" | kubectl create -f -
  kubectl -n forensics wait pod/forensics-toolkit --for=condition=Ready --timeout=120s
  kubectl -n forensics get pod forensics-toolkit -o wide
  echo "$(date -u +%H:%M:%SZ) toolkit pod started on ${RL_NODE}" >> "${RL_EVIDENCE}/notes.txt"
}
```

**Expected:** `pod/forensics-toolkit created`, `pod/forensics-toolkit condition met`, and the pod `Running` on the suspect pod's node. A refusal from Kyverno names the policy: the digest fetched may be older than the one the exception allows. Fetch again, which asks for a touch of a YubiKey unless a connection is open, and check the commit:

```bash
{ git -C ~/GitHub/russetleaf-gitops fetch origin main && git -C ~/GitHub/russetleaf-gitops log -1 --format='origin/main %h %s' origin/main; }
```

**Expected:** the latest commit of `origin/main`; then run the toolkit block again. A second refusal is recorded in the thread with Kyverno's message.

### Step 4: Capture, most volatile first

All of the suspect pod's containers are captured (the application and its sidecars), each into its own folder under `/evidence` in the toolkit pod. First the container IDs, from the pod's status:

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  kubectl -n "${RL_NS}" get pod "${RL_POD}" -o jsonpath='{range .status.containerStatuses[*]}{.name}{" "}{.containerID}{"\n"}{end}' |
    sed 's|containerd://||' > "${RL_EVIDENCE}/containers.txt"
  cat "${RL_EVIDENCE}/containers.txt"
}
```

**Expected:** one line per container, its name and a 64-character ID.

**Memory, network, processes and files** in one run inside the toolkit pod, with the container IDs on its standard input. For each container: its processes (those whose cgroup names the container's ID); a space check, since `/evidence` is an `emptyDir` with a size limit of 20 GiB ("A size limit can be specified for the default medium, which limits the capacity of the `emptyDir` volume"), and its data is lost if the pod leaves the node ("When a Pod is removed from a node for any reason, the data in the `emptyDir` is deleted permanently"); what the kubelet does when the limit is passed is not stated on that page, so the block never lets it get there: a container whose processes' resident memory, doubled, does not fit in what is left is skipped with a line saying so. A core file follows the process's mapped memory, not its resident memory, so it can be larger than the estimate; the drill records the real ratio; a core file of each process with `gcore`, which leaves the process running ("unlike after a crash, after gcore finishes its job the program remains running without any change"); then, from the first process's network namespace, its sockets, addresses and routes; the process list with command lines, each process's environment, open files, memory maps and executable; and the container's writable layer (the overlay's `upperdir`, read from the container's own mount table). `gcore` needs `ptrace` to be allowed by the node's kernel and reads the process's libraries from the host's view, which the drill checks under Talos. The environment files hold the container's secrets (database and cache passwords), which is why the evidence is kept as personal data and secrets are rotated in step 7.

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  echo "$(date -u +%H:%M:%SZ) capture started" >> "${RL_EVIDENCE}/notes.txt"
  cut -d' ' -f2 "${RL_EVIDENCE}/containers.txt" | kubectl -n forensics exec -i forensics-toolkit -- sh -c '
    cd /evidence
    limit=$((20 * 1024 * 1024))
    while read -r cid; do
      [ -n "${cid}" ] || continue
      mkdir -p "${cid}"
      pids="$(grep -l "${cid}" /proc/[0-9]*/cgroup 2>/dev/null | cut -d/ -f3 | sort -n | tr "\n" " ")"
      echo "${cid}: processes ${pids}"
      if [ -z "${pids}" ]; then echo "${cid}: NO PROCESSES FOUND"; continue; fi
      need=$(ps -o rss= -p "$(echo ${pids} | tr " " ",")" | awk "{s += \$1} END {print s * 2}")
      used=$(du -sk /evidence | cut -f1)
      free=$(df -Pk /evidence | awk "NR == 2 {print \$4}")
      if [ $((used + need)) -gt "${limit}" ] || [ "${need}" -gt "${free}" ]; then
        echo "${cid}: NOT ENOUGH SPACE for core files (need ${need} KiB, used ${used} KiB, free ${free} KiB): copy out and run again for this container"
      else
        for p in ${pids}; do
          if gcore -o "${cid}/core" "${p}" > "${cid}/gcore.${p}.log" 2>&1; then echo "core.${p} written"; else echo "core.${p} FAILED"; fi
        done
      fi
      first="${pids%% *}"
      nsenter -t "${first}" -n ss -tanpe > "${cid}/sockets-tcp.txt" 2>&1
      nsenter -t "${first}" -n ss -uanpe > "${cid}/sockets-udp.txt" 2>&1
      nsenter -t "${first}" -n ip addr > "${cid}/ip-addr.txt" 2>&1
      nsenter -t "${first}" -n ip route > "${cid}/ip-route.txt" 2>&1
      ps -o pid,ppid,user,lstart,etimes,stat,args -p "$(echo ${pids} | tr " " ",")" > "${cid}/processes.txt" 2>&1
      for p in ${pids}; do
        tr "\0" "\n" < "/proc/${p}/environ" > "${cid}/environ.${p}" 2>&1
        lsof -n -p "${p}" > "${cid}/lsof.${p}.txt" 2>&1
        cat "/proc/${p}/maps" > "${cid}/maps.${p}" 2>&1
        readlink "/proc/${p}/exe" > "${cid}/exe.${p}" 2>&1
      done
      upper="$(awk "\$5 == \"/\"" "/proc/${first}/mountinfo" | grep -o "upperdir=[^,]*" | head -n 1 | cut -d= -f2)"
      echo "${upper}" > "${cid}/upperdir-path.txt"
      if [ -n "${upper}" ] && [ -d "/host${upper}" ]; then
        if tar -C "/host${upper}" -cpf "${cid}/upperdir.tar" .; then echo "${cid}: writable layer copied"; else echo "${cid}: writable layer FAILED"; fi
      else
        echo "${cid}: writable layer NOT FOUND (${upper})"
      fi
    done
    du -sh /evidence
  '
  echo "$(date -u +%H:%M:%SZ) memory, network, processes and writable layers captured" >> "${RL_EVIDENCE}/notes.txt"
}
```

**Expected:** for each container, its process IDs, `core.<pid> written` for each, and `writable layer copied`, then the size of `/evidence`. `NO PROCESSES FOUND` for a running container means it runs under gVisor: use [the gVisor capture](#gvisor-pods). `NOT ENOUGH SPACE`: run the copy block at the end of this step, delete the copied files in the pod (`kubectl -n forensics exec forensics-toolkit -- sh -c 'rm -rf /evidence/*'`), and run this block again with only that container's line left in `containers.txt`. `FAILED` for a core file: show every failed core file's log, record it in the timeline, and go on:

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  kubectl -n forensics exec forensics-toolkit -- sh -c 'for f in /evidence/*/gcore.*.log; do [ -e "${f}" ] || continue; grep -qi error "${f}" && { echo "== ${f}"; tail -n 5 "${f}"; }; done; true'
}
```

**Expected:** the last lines of each log that holds an error, or nothing.

**The `emptyDir` volumes, the node's packets and kernel log, the pod's objects.** The `emptyDir` volumes are under the kubelet's folder for the pod's UID. The packet capture uses the node's interface for the pod (the host side of the pod's `eth0`, found from its peer's interface index) with `talosctl pcap` for 60 seconds, filtering out the Talos API's own traffic on port 50000 as Talos recommends. Talos allows a packet capture to the `os:operator` and `os:admin` roles only (the `PacketCapture` entry in the source file `machined.go` names the admin and operator roles), and `dmesg` and the container list to `os:reader` too. This runbook reads the `os:admin` talosconfig, kept only in Bitwarden (step 4.7); which role an incident should use is pending decision 8 of the step's spec. First check the Bitwarden CLI in this terminal:

```bash
{
  export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
  [ "$(bw status | jq -r .status)" = unlocked ] && echo "Bitwarden unlocked" || echo "Bitwarden LOCKED"
  [ "$(bw status | jq -r '(.userEmail // "") | endswith("@russetleaf.dev")')" = true ] && echo "project vault: yes" || echo "project vault: NO"
}
```

`project vault: NO`: sign the CLI in with the account's personal API key from the break-glass kit, in a block of its own, not logged, since `bw login --apikey` prompts for `client_id:` and then `client_secret:`, both read from the kit:

```bash
export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
bw login --apikey
```

**Expected:** `You are logged in!`; then run the check block again. Only if it prints `Bitwarden LOCKED`, unlock it in a block of its own, since `bw unlock` asks for `Master password:`, the Bitwarden master password of the project's account, typed from memory:

```bash
export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
export BW_SESSION="$(bw unlock --raw)"
```

Then:

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
  umask 077
  uid="$(kubectl -n "${RL_NS}" get pod "${RL_POD}" -o jsonpath='{.metadata.uid}')"
  kubectl -n forensics exec forensics-toolkit -- sh -c "
    d=/host/var/lib/kubelet/pods/${uid}/volumes/kubernetes.io~empty-dir
    if [ -d \"\${d}\" ]; then tar -C \"\${d}\" -cpf /evidence/emptydir-volumes.tar . && echo 'emptyDir volumes copied'; else echo 'no emptyDir volumes'; fi
  "
  first_cid="$(head -n 1 "${RL_EVIDENCE}/containers.txt" | cut -d' ' -f2)"
  link="$(kubectl -n forensics exec forensics-toolkit -- sh -c "
    p=\$(grep -l '${first_cid}' /proc/[0-9]*/cgroup 2>/dev/null | head -n 1 | cut -d/ -f3)
    peer=''
    if [ -n \"\${p}\" ]; then
      peer=\$(nsenter -t \"\${p}\" -n ip -o link show eth0 | sed -n 's/^[0-9]*: eth0@if\\([0-9]*\\):.*/\\1/p')
    else
      hostns=\$(readlink /proc/1/ns/net)
      for c in \$(grep -l -e '${uid}' -e \"\$(echo '${uid}' | tr - _)\" /proc/[0-9]*/cgroup 2>/dev/null | cut -d/ -f3); do
        [ \"\$(readlink /proc/\${c}/ns/net 2>/dev/null)\" != \"\${hostns}\" ] || continue
        peer=\$(nsenter -t \"\${c}\" -n ip -o link show eth0 2>/dev/null | sed -n 's/^[0-9]*: eth0@if\\([0-9]*\\):.*/\\1/p')
        [ -n \"\${peer}\" ] && break
      done
    fi
    [ -n \"\${peer}\" ] || exit 0
    host=\$(nsenter -t 1 -n ip -o link | awk -F': ' -v i=\"\${peer}\" '\$1 == i { print \$2 }' | cut -d@ -f1)
    echo \"\${peer} \${host}\"
  ")"
  peer="${link%% *}"
  ifname="${link#* }"
  [ "${ifname}" = "${link}" ] && ifname=''
  echo "pod eth0 peer index: ${peer:-NONE}; node interface for the pod: ${ifname:-NOT FOUND}"
  bw sync > /dev/null
  bw get notes 'rl-onprem - talosconfig' > /dev/shm/rl-forensics-talosconfig
  [ -s /dev/shm/rl-forensics-talosconfig ] && echo "talosconfig written" || echo "talosconfig EMPTY"
  if [ -n "${ifname}" ]; then
    talosctl --talosconfig /dev/shm/rl-forensics-talosconfig -n "${RL_NODE_IP}" pcap -i "${ifname}" --duration 60s \
      --bpf-filter "$(tcpdump -dd -y EN10MB 'not port 50000')" -o "${RL_EVIDENCE}/${RL_NODE}-${ifname}.pcap"
  else
    echo "packet capture SKIPPED: the pod's node interface was not found"
  fi
  talosctl --talosconfig /dev/shm/rl-forensics-talosconfig -n "${RL_NODE_IP}" dmesg > "${RL_EVIDENCE}/${RL_NODE}-dmesg.txt"
  talosctl --talosconfig /dev/shm/rl-forensics-talosconfig -n "${RL_NODE_IP}" containers --namespace cri > "${RL_EVIDENCE}/${RL_NODE}-containers.txt"
  rm -f /dev/shm/rl-forensics-talosconfig
  kubectl -n "${RL_NS}" get pod "${RL_POD}" -o yaml > "${RL_EVIDENCE}/pod.yaml"
  kubectl -n "${RL_NS}" get events --field-selector "involvedObject.name=${RL_POD}" -o yaml > "${RL_EVIDENCE}/pod-events.yaml"
  kubectl -n "${RL_NS}" get pod "${RL_POD}" -o jsonpath='{range .status.containerStatuses[*]}{.name}{" "}{.image}{" "}{.imageID}{"\n"}{end}' > "${RL_EVIDENCE}/images.txt"
  ls -la "${RL_EVIDENCE}"
  echo "$(date -u +%H:%M:%SZ) emptyDir, pcap, dmesg, pod objects captured" >> "${RL_EVIDENCE}/notes.txt"
}
```

**Expected:** `emptyDir volumes copied` (or `no emptyDir volumes`), then the peer index of the suspect pod's `eth0` and the node interface whose index it is, a name beginning `lxc`. The index is read with `ip -o link show eth0` inside the pod's network namespace, which prints `eth0@if<index>` from the kernel's link table of that namespace; reading `/sys/class/net/eth0/iflink` there instead would show the toolkit pod's own interface, since `nsenter -n` does not change the `/sys` mounted in the toolkit pod. The process is found by the container's ID in its cgroup, or, for a gVisor pod, where no host process carries the container's ID, by the pod's UID: every process whose cgroup names the UID is tried in turn, skipping those in the host's network namespace, and the first with an `eth0@if<index>` is taken, because gVisor's gofer joins the container's cgroup but runs in a network namespace of its own with no `eth0` (gVisor's `runsc/container/container.go`, `goferNetworkNamespace`); the sandbox process runs in the pod's network namespace, which the drill confirms on a gVisor runner. `NOT FOUND` and `packet capture SKIPPED` are recorded in the timeline; the capture is never started on an empty interface. Then `talosconfig written`, `talosctl pcap` running for 60 seconds, and the folder listing the `.pcap` file (larger than a few bytes if the pod tried to connect), the `dmesg` and containers files, `pod.yaml`, `pod-events.yaml` and `images.txt`. The talosconfig is deleted in the same block. `--namespace cri` lists the Kubernetes workloads' containers (Talos v1.14: `system`, the default, `cri` or `taloscontainers`).

**The object cache,** only if the pod could write to it (a production WordPress pod can; staging runs without Valkey, so the block is skipped there): a dump of Valkey with the `admin` ACL user kept for recovery and forensics, whose password is read from the Secret `valkey-users` and given to `valkey-cli` on its standard input, so it never appears on a command line or in the audit log. Valkey's page gives both halves: `--user` "Used to send ACL style 'AUTH username pass'. Needs `-a`", and "use the `VALKEYCLI_AUTH` environment variable to pass this password more safely"; whether `--user` takes the password from the variable without `-a` is what the drill settles. `REDISCLI_AUTH` is set as well, for releases that read the older name (from Valkey's source, `OLD_CLI_AUTH_ENV`; not on that page). Reading that Secret raises `KubeUnexpectedSecretRead` (expected; say so in the thread).

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  umask 077
  kubectl -n wordpress get secret valkey-users -o jsonpath='{.data.admin}' | base64 -d |
    kubectl -n wordpress exec -i deploy/valkey -c valkey -- sh -c 'read -r p; VALKEYCLI_AUTH="${p}" REDISCLI_AUTH="${p}" valkey-cli --user admin --no-auth-warning --rdb -' \
    > "${RL_EVIDENCE}/valkey.rdb"
  ls -l "${RL_EVIDENCE}/valkey.rdb"
  head -c 5 "${RL_EVIDENCE}/valkey.rdb"; echo
  echo "$(date -u +%H:%M:%SZ) Valkey dumped" >> "${RL_EVIDENCE}/notes.txt"
}
```

**Expected:** `valkey.rdb` with a size above zero, and its first bytes `REDIS` or `VALKEY` (the dump's magic string; anything else means `valkey-cli` wrote status text into the file, which the drill checks). Valkey has no persistence here, so this file is the only copy of what the cache held.

**Copy the evidence from the toolkit pod to the workstation,** with its manifest made in the pod and checked on the workstation:

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  umask 077
  kubectl -n forensics exec forensics-toolkit -- sh -c 'cd /evidence && find . -type f ! -name SHA256SUMS -exec sha256sum {} + > SHA256SUMS && du -sh /evidence'
  mkdir -p "${RL_EVIDENCE}/toolkit"
  kubectl -n forensics exec forensics-toolkit -- tar -C /evidence -cf - . | tar -C "${RL_EVIDENCE}/toolkit" -xf -
  (cd "${RL_EVIDENCE}/toolkit" && sha256sum --quiet -c SHA256SUMS && echo "toolkit evidence matches its manifest")
  echo "$(date -u +%H:%M:%SZ) toolkit evidence copied and checked" >> "${RL_EVIDENCE}/notes.txt"
}
```

**Expected:** the size of `/evidence`, then `toolkit evidence matches its manifest` with no `FAILED` line.

### Step 5: Export the logs before they expire

Loki keeps 7 days of application logs, and the `security` tenant (Falco's events, the audit log) 90 days; the audit log is also archived for a year in the Log Archive account (`rl-org-k8s-audit-<suffix>`). The export runs `logcli` from the workstation through a port-forward to Loki, for each tenant's whole retention window up to now: the pod's namespace for 7 days (application logs, `apps` tenant), and every Falco event and audit event that names the pod for 90 days (`security` tenant). the LogCLI page from Grafana asks for "RFC3339Nano time format, but without timezone at the end" while its own examples end in `Z`; this block follows the examples, and the drill settles it. One query may not span the 90 days: Loki's `max_query_length` is "The limit to length of chunk store queries. 0 to disable.", with a default of `30d1h`, and step 4.6 does not raise it; so the `security` tenant is read in three windows of 30 days, appended in order. **Risk:** none (read-only).

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  umask 077
  kubectl -n logging port-forward svc/logging-loki 3100:3100 > /dev/null 2>&1 &
  pf=$!
  sleep 3
  now="$(date -u +%s)"
  to="$(date -u -d "@${now}" +%Y-%m-%dT%H:%M:%SZ)"
  apps_from="$(date -u -d "@$((now - 7 * 86400))" +%Y-%m-%dT%H:%M:%SZ)"
  sec_from="$(date -u -d "@$((now - 90 * 86400))" +%Y-%m-%dT%H:%M:%SZ)"
  logcli query --addr=http://localhost:3100 --org-id=apps --from="${apps_from}" --to="${to}" --limit=0 --forward --quiet -o jsonl \
    "{namespace=\"${RL_NS}\"}" > "${RL_EVIDENCE}/logs-apps-${RL_NS}.jsonl"
  : > "${RL_EVIDENCE}/logs-audit-${RL_POD}.jsonl"
  : > "${RL_EVIDENCE}/logs-falco-${RL_POD}.jsonl"
  for w in 3 2 1; do
    wf="$(date -u -d "@$((now - w * 30 * 86400))" +%Y-%m-%dT%H:%M:%SZ)"
    wt="$(date -u -d "@$((now - (w - 1) * 30 * 86400))" +%Y-%m-%dT%H:%M:%SZ)"
    logcli query --addr=http://localhost:3100 --org-id=security --from="${wf}" --to="${wt}" --limit=0 --forward --quiet -o jsonl \
      "{job=\"kube-audit\"} |= \"${RL_POD}\"" >> "${RL_EVIDENCE}/logs-audit-${RL_POD}.jsonl" || echo "audit window ${wf} to ${wt} FAILED"
    logcli query --addr=http://localhost:3100 --org-id=security --from="${wf}" --to="${wt}" --limit=0 --forward --quiet -o jsonl \
      "{priority=~\".+\"} |= \"${RL_POD}\"" >> "${RL_EVIDENCE}/logs-falco-${RL_POD}.jsonl" || echo "Falco window ${wf} to ${wt} FAILED"
  done
  kill "${pf}"
  wc -l "${RL_EVIDENCE}"/logs-*.jsonl
  echo "$(date -u +%H:%M:%SZ) logs exported: apps ${apps_from} to ${to}, security ${sec_from} to ${to}" >> "${RL_EVIDENCE}/notes.txt"
}
```

**Expected:** no `FAILED` line, then three files, each with a line count, and a `total` line; the application logs above zero. A `FAILED` window (for example a query-length error) is recorded in the timeline with the message `logcli` prints. The Hubble flows and DNS records are added once step 6.3 sends them to Loki (see [Left for other steps](#left-for-other-steps)).

### Step 6: Hash and upload the evidence

Close the timeline in `notes.txt` (what was seen, what was done, anything that went wrong), then make the workstation's own manifest of every file and upload the folder to the evidence bucket in the Log Archive account, with the permission set `forensic-upload`, which can write objects but not read, list or delete them. A file over 8 MB is sent as a multipart upload (the CLI's `multipart_threshold`, "Default - 8MB"), and with a KMS key "the requester must have … The `kms:Decrypt` and `kms:GenerateDataKey` actions on the key", so the permission set holds those two actions on the bucket's key, limited to S3 on that bucket; that, and `s3:AbortMultipartUpload` with a lifecycle rule for incomplete uploads, is pending decision 6 of the step's spec. The bucket keeps each object for a year under Object Lock, and the organization trail records every upload. The AWS sign-in was checked in Checks, step 3; if the session has expired since, run that step's `aws sso login` block again.

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  aws sts get-caller-identity --profile rl-logs-forensic-upload --query Arn --output text
  direnv exec envs/security sh -c '[ -n "${TF_VAR_state_passphrase}" ]' && echo "state passphrase set"
  bucket="$(direnv exec envs/security tofu -chdir=envs/security output -raw forensic_evidence_bucket)"
  echo "bucket: ${bucket}"
  echo "${bucket}" > "${HOME}/.local/state/russetleaf/forensics/bucket.txt"
  echo "Finished: $(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "${RL_EVIDENCE}/notes.txt"
  (cd "${RL_EVIDENCE}" && find . -type f ! -name SHA256SUMS -exec sha256sum {} + | sort -k 2 > SHA256SUMS && wc -l SHA256SUMS)
  aws s3 cp "${RL_EVIDENCE}" "s3://${bucket}/${RL_INCIDENT}/" --recursive --only-show-errors --profile rl-logs-forensic-upload &&
    echo "uploaded to s3://${bucket}/${RL_INCIDENT}/"
  echo "${RL_INCIDENT}: manifest $(sha256sum "${RL_EVIDENCE}/SHA256SUMS" | cut -d' ' -f1)"
}
```

**Expected:** an ARN containing `AWSReservedSSO_forensic-upload_`, `state passphrase set`, the bucket `rl-org-forensic-evidence-<suffix>`, the number of files in the manifest, `uploaded to s3://...`, and the line `<incident>: manifest <hash>`. Post that last line and the bucket's name in the incident thread, so the thread holds the manifest's hash outside the bucket too. The time of this message is the drill's end time.

**Check the upload with a reader identity,** since `forensic-upload` cannot list or read: the read-only permission set `forensic-read` (profile `rl-logs-forensic-read`; name pending decision 4) lists the objects and reads the uploaded manifest back. If its session has expired, the same `aws sso login` block signs in for both profiles.

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  bucket="$(cat "${HOME}/.local/state/russetleaf/forensics/bucket.txt")"
  echo "objects: $(aws s3api list-objects-v2 --bucket "${bucket}" --prefix "${RL_INCIDENT}/" --query 'KeyCount' --output text --profile rl-logs-forensic-read)"
  echo "local files: $(find "${RL_EVIDENCE}" -type f | wc -l)"
  aws s3 cp "s3://${bucket}/${RL_INCIDENT}/SHA256SUMS" - --profile rl-logs-forensic-read | cmp -s - "${RL_EVIDENCE}/SHA256SUMS" &&
    echo "uploaded manifest matches" || echo "uploaded manifest DIFFERS"
}
```

**Expected:** `objects:` and `local files:` the same number (below 1,000, the page size of one listing), and `uploaded manifest matches`. A difference means the upload is incomplete: run the upload block again, which uploads every file again, then this check. Step 8 deletes the workstation's copy only after this check passes.

### Step 7: Hand off

In this order, each recorded in the thread:

1. **Personal data:** the [personal data breach runbook](https://docs.russetleaf.dev/runbooks/) (`personal-data-breach.md`, step 5.12). Its 72-hour clock started when the compromise was found, not now.
2. **Credentials:** every Secret the pod's namespace holds and every key the pod could reach are treated as leaked: the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/), and for the in-cluster passwords the rotation job by hand ([`SecretRotationFailed.md`](SecretRotationFailed.md), its Fixes give the command), and WordPress's keys and salts.
3. **The database and content,** if the pod could change them: the WordPress compromise runbook (`wordpress-compromise.md`, step 7.14).
4. **A postmortem** for every SEV1 and SEV2 ([`incident-response.md`](incident-response.md), Related), from the thread's timeline and `notes.txt`.

**Expected:** a line in the thread for each of the four, naming the runbook started (or "not needed", with the reason) and its time.

### Step 8: Clean up and turn the automation back on

Only after step 7 has started the rotations, since the replacement pod still runs with the old Secrets until then, and only after step 6's reader check passed. **Risk:** low. **Reversible:** no (the quarantined pod and the copy of the evidence in the toolkit pod are deleted; the uploaded copy stays).

1. **Flush the object cache** (production only; staging has none), which may hold content the attacker injected (already dumped in step 4):

    ```bash
    {
      . "${HOME}/.local/state/russetleaf/forensics/current.env"
      cd ~/GitHub/russetleaf-infra
      kubectl -n wordpress get secret valkey-users -o jsonpath='{.data.admin}' | base64 -d |
        kubectl -n wordpress exec -i deploy/valkey -c valkey -- sh -c 'read -r p; VALKEYCLI_AUTH="${p}" REDISCLI_AUTH="${p}" valkey-cli --user admin --no-auth-warning FLUSHALL'
    }
    ```

    **Expected:** `OK`.

2. **Delete the quarantined pod and the toolkit pod, make the node schedulable again (unless it was cordoned before the incident: Checks, step 6), and turn automated sync back on** for the root Application, which restores the other Applications' sync policies from Git within its next sync:

    ```bash
    {
      . "${HOME}/.local/state/russetleaf/forensics/current.env"
      cd ~/GitHub/russetleaf-infra
      kubectl -n "${RL_NS}" delete pod "${RL_POD}" --wait=false
      kubectl -n forensics delete pod forensics-toolkit --wait=false
      kubectl uncordon "${RL_NODE}"
      kubectl -n argocd patch application root --type merge -p '{"spec":{"syncPolicy":{"automated":{"prune":true,"selfHeal":true}}}}'
      sleep 60
      kubectl -n argocd get applications root ${RL_APPS} -o custom-columns='NAME:.metadata.name,AUTOMATED:.spec.syncPolicy.automated,SYNC:.status.sync.status,HEALTH:.status.health.status'
    }
    ```

    **Expected:** both pods deleted, `node/<node> uncordoned`, `application.argoproj.io/root patched`, and every row with `AUTOMATED` set again, `Synced` and `Healthy`. An Application still without `AUTOMATED` after a few minutes: run the block's last line again after another minute; if it still lacks it, record it in the thread and patch that Application the same way as `root`. If the node was cordoned before the incident, run `kubectl cordon <node>` again and say so in the thread.

3. **Delete the local copies and leave `platform-admin`:** the evidence is in the bucket, and the workstation's copy holds personal data and secrets.

    ```bash
    {
      . "${HOME}/.local/state/russetleaf/forensics/current.env"
      rm -rf "${RL_EVIDENCE}" "${HOME}/.local/state/russetleaf/forensics/bucket.txt" "${HOME}/.local/state/russetleaf/forensics/current.env" "${HOME}/.local/state/russetleaf/forensics/access.env" /dev/shm/rl-forensics-kubeconfig
      ls -la "${HOME}/.local/state/russetleaf/forensics/" /dev/shm | grep -c -e rl-forensics -e rl-onprem-incident
      cd ~/GitHub/russetleaf-infra && kubectl oidc-login clean
    }
    ```

    **Expected:** `0`, then `Deleted the token cache at …`. Then, in a browser, open the Google Admin console, `https://admin.google.com`, and sign in as `<name>-admin@russetleaf.dev` (the password from the Bitwarden item `Google Workspace russetleaf - super admin login`, then a touch of a YubiKey). Go to **Menu → Directory → Groups**, select `russetleaf-platform-admin@russetleaf.dev`, then **Members**. Point to the daily account's row and select **Remove**, then **Remove Members** to confirm. **Expected:** the daily account is no longer listed. With Dex's one-hour tokens, the role ends within the hour, and at once for this workstation since its cache was cleared. If the break-glass kubeconfig was used, its copy is already deleted by the block above; record its use in the thread for the postmortem, which decides whether the break-glass credential is replaced (its procedure, `lost-access.md`, is written by step 4.7).

4. **Lock the Bitwarden CLI** if it was unlocked during the incident, in a block of its own, not logged, since `unset` must act on the terminal itself:

    ```bash
    export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
    bw lock
    unset BW_SESSION BITWARDENCLI_APPDATA_DIR
    ```

    **Expected:** `Your vault is locked.`; the data folder's setting is also cleared, so a later `bw` command in this terminal uses the default folder again.

5. **Close the incident:** reply in its thread, and post the same line in `#rl-critical`: `SEV<n> resolved <time, New York>: compromised container <namespace>/<pod>; evidence <incident> uploaded (manifest <hash>, the line posted in step 6); handed off: <runbooks from step 7>; postmortem due <date>.` ([`incident-response.md`](incident-response.md)). **Expected:** the message posted; the postmortem is then written from the thread.

## gVisor pods

The processes of a gVisor pod (the CI runners, [ADR 1009](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1009-gvisor-sandboxing/)) run inside gVisor's own kernel, so the host's tools see only the sandbox and `gcore` does not reach them. gVisor's own tool, `runsc`, does: `runsc debug --stacks` "collects stack traces while the sandbox is running", and `runsc checkpoint` saves state with "an optional --leave-running flag that allows the container to continue to run after the checkpoint has been made". gVisor's checkpoint path annotation "configures the snapshot destination for the whole sandbox", so the sandbox is checkpointed once, through its first container; whether that ID checkpoints the whole sandbox is not documented, and the drill settles it. The toolkit runs the node's own `runsc` in the host's mount namespace (`nsenter -t 1 -m`), with the state directory (`--root`) read from the running `runsc` processes' command lines, since gVisor documents it only as "logged to `runsc` logs"; `runsc list` and `runsc ps` are not on gVisor's documentation pages, so their output is kept as found.

This writes to the host: a folder under the kubelet's folder for the toolkit pod's `emptyDir`, and the checkpoint image there. [ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/) describes the toolkit with a read-only `hostPath`; running `runsc` in the host's mount namespace, rather than mounting gVisor's state directory, is pending decision 7 of the step's spec. The checkpoint image lands in the `emptyDir` of the toolkit and counts against its 20 GiB, so the block checks the space first: the sandbox's memory, doubled, must fit. Follow steps 1 to 3, then this block instead of step 4's first capture block, then the rest of step 4 from the `emptyDir` block on.

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  uid="$(kubectl -n forensics get pod forensics-toolkit -o jsonpath='{.metadata.uid}')"
  mem_ki="$(kubectl -n "${RL_NS}" get pod "${RL_POD}" -o json | jq '[.spec.containers[].resources.limits.memory // "0" | if test("Gi$") then (sub("Gi$"; "") | tonumber * 1048576) elif test("Mi$") then (sub("Mi$"; "") | tonumber * 1024) else 0 end] | add')"
  cut -d' ' -f2 "${RL_EVIDENCE}/containers.txt" | kubectl -n forensics exec -i forensics-toolkit -- sh -c "
    root=\$(ps -eo comm=,args= | awk '\$1 ~ /^runsc/ { for (i = 2; i <= NF; i++) if (\$i ~ /^--root=\\//) print substr(\$i, 8) }' | sort -u | head -n 1)
    echo \"runsc root: \${root}\"
    if [ -z \"\${root}\" ]; then
      echo 'STOP: no runsc process found on this node'
    else
      runsc() { nsenter -t 1 -m -- runsc --root=\"\${root}\" \"\$@\"; }
      runsc list > /evidence/runsc-list.txt 2>&1
      first=''
      while read -r cid; do
        [ -n \"\${cid}\" ] || continue
        [ -n \"\${first}\" ] || first=\"\${cid}\"
        mkdir -p /evidence/\${cid}
        if runsc debug --stacks \${cid} > /evidence/\${cid}/runsc-stacks.txt 2>&1; then echo \"\${cid}: stacks written\"; else echo \"\${cid}: stacks FAILED\"; fi
        runsc ps \${cid} > /evidence/\${cid}/runsc-ps.txt 2>&1
      done
      need=\$((${mem_ki} * 2))
      used=\$(du -sk /evidence | cut -f1)
      free=\$(df -Pk /evidence | awk 'NR == 2 {print \$4}')
      if [ \"\${need}\" -eq 0 ] || [ \$((used + need)) -gt \$((20 * 1024 * 1024)) ] || [ \"\${need}\" -gt \"\${free}\" ]; then
        echo \"sandbox: checkpoint SKIPPED (need \${need} KiB, used \${used} KiB, free \${free} KiB; no memory limit counts as unknown)\"
      else
        host_dir=/var/lib/kubelet/pods/${uid}/volumes/kubernetes.io~empty-dir/evidence/sandbox-checkpoint
        nsenter -t 1 -m -- mkdir -p \${host_dir}
        if runsc checkpoint --image-path=\${host_dir} --leave-running \${first} > /evidence/runsc-checkpoint.log 2>&1; then echo 'sandbox: checkpoint written'; else echo 'sandbox: checkpoint FAILED (see runsc-checkpoint.log)'; fi
      fi
    fi
  "
}
```

**Expected:** the `runsc` state directory (a path beginning with `/`), then for each container `stacks written`, then `sandbox: checkpoint written`, and the container still running afterwards (`kubectl -n "${RL_NS}" get pod "${RL_POD}"`, after loading `current.env`). `STOP` means no `runsc` runs on the node: the pod is not under gVisor; go back to step 4's first capture block. `checkpoint SKIPPED` or `FAILED` is recorded in the timeline with its log, and the stacks and process lists are kept as the capture. The writable layer of a gVisor pod is inside the sandbox, in the checkpoint image.

## A suspected node compromise

When the node itself may be compromised (a container escape), capture first, then isolate it. Talos has no shell, signed kernel modules and disks sealed to the node's TPM, so whole-node memory and disk images are not taken ([ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/)); the node's state is read through the Talos API.

1. **After step 4,** capture the node's processes, connections, services and a support bundle with the `os:admin` talosconfig (pending decision 8 of the step's spec). First check the Bitwarden CLI in this terminal:

    ```bash
    {
      export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
      [ "$(bw status | jq -r .status)" = unlocked ] && echo "Bitwarden unlocked" || echo "Bitwarden LOCKED"
      [ "$(bw status | jq -r '(.userEmail // "") | endswith("@russetleaf.dev")')" = true ] && echo "project vault: yes" || echo "project vault: NO"
    }
    ```

    `project vault: NO`: sign the CLI in with the account's personal API key from the break-glass kit, in a block of its own, not logged, since `bw login --apikey` prompts for `client_id:` and then `client_secret:`, both read from the kit:

    ```bash
    export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
    bw login --apikey
    ```

    **Expected:** `You are logged in!`; then run the check block again. Only if it prints `Bitwarden LOCKED`, unlock it in a block of its own, since `bw unlock` asks for `Master password:`, the Bitwarden master password of the project's account, typed from memory:

    ```bash
    export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
    export BW_SESSION="$(bw unlock --raw)"
    ```

    Then:

    ```bash
    {
      . "${HOME}/.local/state/russetleaf/forensics/current.env"
      cd ~/GitHub/russetleaf-infra
      export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
      umask 077
      bw sync
      bw get notes 'rl-onprem - talosconfig' > /dev/shm/rl-forensics-talosconfig
      if [ -s /dev/shm/rl-forensics-talosconfig ]; then
        echo "talosconfig written"
        t="talosctl --talosconfig /dev/shm/rl-forensics-talosconfig -n ${RL_NODE_IP}"
        ${t} processes > "${RL_EVIDENCE}/${RL_NODE}-processes.txt"
        ${t} netstat -a -p -k > "${RL_EVIDENCE}/${RL_NODE}-netstat.txt"
        ${t} service > "${RL_EVIDENCE}/${RL_NODE}-services.txt"
        ${t} support --no-encryption --output "${RL_EVIDENCE}/${RL_NODE}-support.zip"
      else
        echo "talosconfig EMPTY: node state not captured"
      fi
      rm -f /dev/shm/rl-forensics-talosconfig
      ls -la "${RL_EVIDENCE}" | grep "${RL_NODE}"
      echo "$(date -u +%H:%M:%SZ) node state captured" >> "${RL_EVIDENCE}/notes.txt"
    }
    ```

    **Expected:** `Syncing complete.`, `talosconfig written`, then the four files listed, the support bundle the largest. `talosctl service` with no name lists every service ("Retrieve the state of a service (or all services)"). `netstat -a -p -k` lists every socket with its program and the pods' sockets too (`-n` is `--nodes` in `talosctl`, not "numeric"). `--no-encryption` writes the bundle as it is: by default it "will only be decryptable by the Sidero Labs team".

2. **Upload** the node's files with the evidence, with the same block as step 6, run again after these files are in the folder:

    ```bash
    {
      . "${HOME}/.local/state/russetleaf/forensics/current.env"
      cd ~/GitHub/russetleaf-infra
      aws sts get-caller-identity --profile rl-logs-forensic-upload --query Arn --output text
      direnv exec envs/security sh -c '[ -n "${TF_VAR_state_passphrase}" ]' && echo "state passphrase set"
      bucket="$(cat "${HOME}/.local/state/russetleaf/forensics/bucket.txt")"
      echo "bucket: ${bucket}"
      (cd "${RL_EVIDENCE}" && find . -type f ! -name SHA256SUMS -exec sha256sum {} + | sort -k 2 > SHA256SUMS && wc -l SHA256SUMS)
      aws s3 cp "${RL_EVIDENCE}" "s3://${bucket}/${RL_INCIDENT}/" --recursive --only-show-errors --profile rl-logs-forensic-upload &&
        echo "uploaded to s3://${bucket}/${RL_INCIDENT}/"
      echo "${RL_INCIDENT}: manifest $(sha256sum "${RL_EVIDENCE}/SHA256SUMS" | cut -d' ' -f1)"
    }
    ```

    **Expected:** an ARN containing `AWSReservedSSO_forensic-upload_`, `state passphrase set`, `bucket:` the bucket step 6 recorded, the number of files, `uploaded to s3://...` and the new manifest line, posted in the thread; then step 6's reader check again. An error instead of the ARN: run Checks, step 3's `aws sso login` block, then this block again.

3. **Disconnect the node's network cable** at the node (`rl-onprem-cp0<n>`'s only network port). etcd keeps its quorum with the other two nodes ([ADR 1020](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1020-three-node-ha-onprem-cluster/)), and the cluster marks the node `NotReady` within about a minute. **Expected:** `kubectl get nodes` shows the node `NotReady` and the other two `Ready`. Record the time in the thread.
4. **Hand off** to the cluster compromise runbook (`cluster-compromise.md`, step 7.14), which decides between reinstalling the node and rebuilding the cluster; the node stays disconnected until then.

## EKS (aws.russetleaf.dev)

Left for Phase 3 [step 5.1c](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/plan/#step-51c-forensic-hold-and-forensics-drill-on-eks): the forensic hold on `demo-down` and the demo safety net, Karpenter's `karpenter.sh/do-not-disrupt` annotation on the node, SSM Session Manager and AVML for the node's memory, the node's EBS snapshot tagged `ForensicHold=true`, and the isolation security group, as [ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/)'s table describes. Steps 1 to 8 above apply there unchanged except where that step says.

## Rehearsal

The drill of step 7.13, in staging, then yearly ([exercise program](https://docs.russetleaf.dev/exercises/)): with staging up, send a request to the staging WordPress pod with a unique marker string in its URL; run `kubectl -n wordpress-staging exec <pod> -- sleep 600` (a Falco allow-list alert) and write a file to `/tmp` in the pod; then follow this runbook from Checks, step 1, timing from the Falco alert to the message in the thread that reports the upload. The step's acceptance criteria list what is checked afterwards: the marker in the core files (`grep -a <marker> core.*`), the `sleep` process and the `/tmp` file in the evidence, the `DROPPED` flows, the probes still passing on a control-plane node under the quarantine, the replacement serving, the quarantine not reverted, every file matching its hash, the refused deletes, `KubeWorkloadCreatedOutsideArgoCD` raised, and the capture repeated on a gVisor runner pod. The drill also settles what the documentation does not: the `logcli` time format, `valkey-cli --user` with the environment password and a clean dump, `gcore` under Talos, `runsc`'s state directory and checkpoint, the `emptyDir`'s size, and kubelogin from the infra clone.

## Left for other steps

What this draft cannot settle yet, each to be added by the step named:

- **Step 7.13** itself: the toolkit image and its digest (decision 1 of its spec), the Kyverno exception moved into step 6.1's policies, the evidence bucket and its OpenTofu output `forensic_evidence_bucket`, the two permission sets and the AWS CLI profile names (pending decisions of its spec), `logcli` pinned in `russetleaf-infra`'s `.mise.toml` at Loki's version, the deploy pull request that moves the `forensics` Application into `bootstrap/onprem`, and every command checked by the verifier and the drill.
- **Step 4.6** (logging, unmerged): the `KubeWorkloadCreatedOutsideArgoCD` alert and its runbook link, Loki's Service `logging-loki` that step 5 reads, and the links to this runbook from the audit runbooks.
- **Step 6.2** (Argo Rollouts, decisions pending): if WordPress becomes a `Rollout`, whether step 1 also pauses it, and whether step 2's selector label is still the right one to remove.
- **Steps 5.5 and 5.6:** the commands that cancel a running `staging-test` run and hold staging during an incident.
- **Step 6.3:** the Loki queries for Hubble's flows and DNS records, added to step 5.
- **Step 7.1:** the labels Falcosidekick gives Falco's events in Loki, which step 5's Falco query assumes (`priority`).

## Escalation

Declare SEV1 as soon as the capture shows the compromise is real ([`incident-response.md`](incident-response.md)). Escalate to the vendor's security contact for a vulnerability in their product (WordPress, a plugin, an image), and to the cluster compromise runbook (`cluster-compromise.md`, step 7.14) when the node or the cluster's credentials are involved.

## Related

- [`incident-response.md`](incident-response.md); `KubeWorkloadCreatedOutsideArgoCD.md` (raised by the toolkit pod; written by step 4.6)
- `platform/forensics/README.md` in this repository: the namespace, the quarantine policy, the toolkit pod and the Application not yet deployed
- The [runbook index](https://docs.russetleaf.dev/runbooks/), and the step 7.13 spec's acceptance criteria

## References

- GDB: ["gcore"](https://sourceware.org/gdb/current/onlinedocs/gdb.html/gcore-man.html), checked 2026-12-28
- Sidero Labs: ["talosctl" CLI reference, v1.14](https://docs.siderolabs.com/talos/v1.14/reference/cli) (`pcap`, its `--bpf-filter` example and the port 50000 advice; `dmesg`; `containers --namespace`; `processes`; `netstat -a -p -k`, and `-n` as `--nodes`; `service`; `support --no-encryption`), checked 2026-12-28
- Sidero Labs: Talos source, [`machined.go`](https://raw.githubusercontent.com/siderolabs/talos/main/internal/app/machined/pkg/system/services/machined.go) (the roles allowed each API call: `PacketCapture` admin and operator, `Read` admin only, `Dmesg`, `Containers`, `Processes` and `Netstat` reader too), checked 2026-12-28
- Sidero Labs: ["Role-based access control (RBAC)"](https://docs.siderolabs.com/talos/v1.14/security/rbac), checked 2026-12-28
- Cilium: ["Deny Policies"](https://docs.cilium.io/en/stable/security/policy/deny/) (deny over allow; "Pods will enter default-deny mode as soon a single policy selects it"), checked 2026-12-28
- Cilium: ["Layer 3 Policies"](https://docs.cilium.io/en/stable/security/policy/layer3/) (the entities), checked 2026-12-28
- Cilium: pull request [#17823](https://github.com/cilium/cilium/pull/17823) (the local host running the API server labeled "reserved:host,reserved:kube-apiserver"), checked 2026-12-28
- Cilium: ["Kubernetes concepts"](https://docs.cilium.io/en/latest/network/kubernetes/concepts/) ("Cilium will always allow all ingress traffic from the local host to each pod"), checked 2026-12-28
- Cilium: ["Policy Enforcement"](https://docs.cilium.io/en/stable/security/network/policyenforcement/) (replies allowed for allow rules), checked 2026-12-28
- Kubernetes: ["ReplicaSet"](https://kubernetes.io/docs/concepts/workloads/controllers/replicaset/) ("You can remove Pods from a ReplicaSet by changing their labels"), ["Service"](https://kubernetes.io/docs/concepts/services-networking/service/) (the controller updates the Service's EndpointSlices from its selector) and ["Volume types"](https://kubernetes.io/docs/reference/storage/volume-types/) (the `emptyDir` size limit, and its data deleted when the pod leaves the node), checked 2026-12-28
- Grafana Loki: ["Configuration"](https://grafana.com/docs/loki/latest/configure/) (`max_query_length`, default `30d1h`), checked 2026-12-28
- Argo CD: ["Automated Sync Policy"](https://argo-cd.readthedocs.io/en/stable/user-guide/auto_sync/) (`automated.enabled`), checked 2026-12-28
- gVisor: ["Debugging"](https://gvisor.dev/docs/user_guide/debugging/) and ["Checkpoint/Restore"](https://gvisor.dev/docs/user_guide/checkpoint_restore/), checked 2026-12-28
- Valkey: ["valkey-cli"](https://valkey.io/topics/cli/) (`--rdb -` to standard output, `--user` "Needs `-a`", `VALKEYCLI_AUTH`), checked 2026-12-28
- Bitwarden: CLI source, `apps/cli/src/auth/commands/login.command.ts` (the `client_id:` and `client_secret:` prompts) and `apps/cli/src/utils.ts` (`Master password:`), checked 2026-12-28
- Grafana Loki: ["LogCLI getting started"](https://grafana.com/docs/loki/latest/query/logcli/getting-started/) (`--org-id`, `--limit` 0 "will fetch all entries", `-o jsonl`, the time format), checked 2026-12-28
- kubelogin: ["Usage"](https://github.com/int128/kubelogin/blob/master/docs/usage.md) (the `clean` command), checked 2026-12-28
- Google: ["Add or invite users to a group"](https://knowledge.workspace.google.com/admin/groups/add-or-invite-users-to-a-group) and ["Remove or ban users from a group"](https://knowledge.workspace.google.com/admin/groups/remove-or-ban-users-from-a-group), checked 2026-12-28
- AWS: ["Configuring IAM Identity Center authentication with the AWS CLI"](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sso.html) (the `botocore-client-` approval screen), checked 2026-12-28
- AWS: ["AWS CLI S3 configuration"](https://docs.aws.amazon.com/cli/latest/topic/s3-config.html) (`multipart_threshold`, default 8 MB), checked 2026-12-28
- AWS: ["Uploading and copying objects using multipart upload"](https://docs.aws.amazon.com/AmazonS3/latest/userguide/mpuoverview.html) (the KMS permissions a multipart upload needs), checked 2026-12-28
- AWS: ["Locking objects with Object Lock"](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html), checked 2026-12-27
