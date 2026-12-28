# Runbook: compromised container

> [!IMPORTANT]
> **Not yet checked by the verifier, not rehearsed.** Drafted ahead of Phase 1 [step 7.13](https://docs.russetleaf.dev/specs/phase-1/7.13-compromised-container/) from the vendors' documentation; the commands run on nothing that exists yet (the toolkit image, the evidence bucket, the two permission sets). The step's drill in staging checks every command and fixes this runbook where it is wrong. The parts left for other steps are listed in [Left for other steps](#left-for-other-steps).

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

Commands run from the workstation, in the `russetleaf-infra` clone (`~/GitHub/russetleaf-infra`), whose `.mise.toml` pins `kubectl`, `talosctl` and the AWS CLI. Every block below starts by moving there and loading the incident's variables from `~/.local/state/russetleaf/forensics/`, so it can be pasted on its own.

1. **Declare the incident** as [`incident-response.md`](incident-response.md) describes: a new message in `#rl-critical`, `SEV<n> declared <time, New York>: possible compromised container <namespace>/<pod>.`, with `Following: compromised-container.md`. Record each step's result in its thread, with the time.
2. **The WireGuard tunnel** to the on-premises network:

    ```bash
    nmcli connection up rl-onprem-vpn
    ```

    **Expected:** `Connection successfully activated`. If it is already up, the command says so, which is also fine.

3. **The cluster identity, as `platform-admin`.** The daily kubeconfig signs in through kubelogin to Dex, which signs in with Google on russetleaf.dev and gives the operator the `operator` role only ([step 4.7](https://docs.russetleaf.dev/specs/phase-1/4.7-cluster-access/)). Labeling pods, patching Argo CD's Applications, cordoning a node and creating the toolkit pod all need `platform-admin`, which the operator reaches by joining its Google Workspace group for the incident (step 4.7, decision 3B):
    1. In a browser, open the Google Admin console, `https://admin.google.com`, and sign in as the admin-only account `<name>-admin@russetleaf.dev`: the sign-in page asks for the account's password, from the Bitwarden item `Google Workspace russetleaf - super admin login`, then a touch of a YubiKey.
    2. Go to **Menu → Directory → Groups**, open `russetleaf-platform-admin@russetleaf.dev`, then **Members**. Select **Add members**, choose the operator's daily account `<name>@russetleaf.dev`, and select **Add To Group**. **Expected:** the daily account is listed among the members.
    3. Clear kubelogin's cached token, so the next command signs in again and receives the new group, and check the identity:

        ```bash
        { cd ~/GitHub/russetleaf-infra && kubectl oidc-login clean && kubectl auth whoami; }
        ```

        The browser opens Google sign-in through Dex: choose the daily account `<name>@russetleaf.dev`; Google asks for its password, from the Bitwarden item `Google Workspace russetleaf - operator login`, then a touch of a YubiKey. **Expected:** `kubectl auth whoami` shows `oidc:<name>@russetleaf.dev` and, among its groups, `oidc:russetleaf-platform-admin@russetleaf.dev`. A group that is missing means the membership has not reached Dex yet: wait a minute and run the block again.

    **If Dex or Google sign-in is down,** use the break-glass kubeconfig instead, which raises `KubeBreakGlassAdminUsed` in `#rl-security` and `#rl-critical` (expected; say so in the thread). First check whether the Bitwarden CLI is unlocked in this terminal:

    ```bash
    { export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"; [ "$(bw status | jq -r .status)" = unlocked ] && echo "Bitwarden unlocked" || echo "Bitwarden LOCKED"; }
    ```

    Only if it prints `Bitwarden LOCKED`, unlock it in a block of its own, since `bw unlock` asks for `Master password`: the Bitwarden master password of the project's account, typed from memory:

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

4. **Record the incident's facts.** Each `read` prompts, so this block is pasted on its own; it asks for the suspect pod's namespace and name (from the alert) and the alert's time in UTC:

    ```bash
    read -r -p 'Namespace of the suspect pod: ' rl_ns
    read -r -p 'Name of the suspect pod: ' rl_pod
    read -r -p 'Time of the alert, UTC (YYYY-MM-DDTHH:MM:SSZ): ' rl_alert
    ```

    Then, in one block, find the pod's node and the Argo CD Applications that deploy to its namespace, create the incident's folder, and write the variables every later block loads:

    ```bash
    {
      cd ~/GitHub/russetleaf-infra
      d="${HOME}/.local/state/russetleaf/forensics"
      mkdir -p "${d}" && chmod 700 "${d}"
      touch "${d}/access.env"
      . "${d}/access.env"
      node="$(kubectl -n "${rl_ns}" get pod "${rl_pod}" -o jsonpath='{.spec.nodeName}')"
      [ -n "${node}" ] || { echo "STOP: pod ${rl_ns}/${rl_pod} not found"; exit 1; }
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
    }
    ```

    **Expected:** the variables printed, with a node name `rl-onprem-cp0<n>`, its address, and the Applications of that namespace (in `wordpress`: `mariadb`, `secret-rotation`, `valkey`, `wordpress`). `STOP` means the namespace or pod was mistyped: run the `read` block again. From here on, keep the timeline in `notes.txt` with `vim "${HOME}/.local/state/russetleaf/forensics/<incident>/notes.txt"`, one line per action, alongside the incident thread.

5. **Decide the path:**
    - the pod runs under gVisor (`kubectl -n <namespace> get pod <pod> -o jsonpath='{.spec.runtimeClassName}'` prints `gvisor`): follow Fixes, steps 1 to 3, then [the gVisor capture](#gvisor-pods) instead of step 4, then steps 5 to 8;
    - the node itself may be compromised (a container escape: a process outside every container, a changed node file, an alert about the node): follow every step, then [the node section](#a-suspected-node-compromise) before step 8;
    - otherwise, every step in order.

## Likely causes

- A vulnerable WordPress plugin or theme, or WordPress itself, exploited through the site.
- A stolen administrator session or password used to upload code (a plugin, a theme edit).
- A compromised image or dependency (then also the supply-chain compromise runbook, `supply-chain-compromise.md`, step 7.14).
- A false alarm: a person's own `kubectl exec`, a test, or an allow-list missing a legitimate process. The capture is still taken; it costs minutes and settles the question.

## Fixes

Every step is a **command** that changes the cluster outside Git, which is expected in this procedure ([ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/)); post each in the incident thread. Step 8 returns the cluster to what Git holds.

### Step 1: Freeze the automation

Turn off automated sync, and with it self-heal, on the root Application first, then on every Application of the pod's namespace: the root Application would otherwise restore the others' sync policies from Git, and their self-heal would undo the quarantine label and the changed selector. **Risk:** low; Git changes are not applied until step 8. **Reversible:** yes (step 8).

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

Label the pod for the quarantine policy (`CiliumClusterwideNetworkPolicy` `quarantine`, in `platform/forensics/`), which denies all its traffic except the kubelet's probes from its own node; remove one label its ReplicaSet selects on, so the ReplicaSet starts a clean replacement and the Service stops sending it requests; and cordon the node, without draining it. **Risk:** low; the replacement serves while the pod is cut off. **Reversible:** yes, but the pod is deleted in step 8 rather than returned to service.

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  kubectl -n "${RL_NS}" label pod "${RL_POD}" rl/quarantine=true
  rs="$(kubectl -n "${RL_NS}" get pod "${RL_POD}" -o jsonpath='{.metadata.ownerReferences[?(@.kind=="ReplicaSet")].name}')"
  if [ -n "${rs}" ]; then
    key="$(kubectl -n "${RL_NS}" get replicaset "${rs}" -o json |
      jq -r '.spec.selector.matchLabels | keys - ["pod-template-hash", "rollouts-pod-template-hash", "app.kubernetes.io/name"] | .[0] // "app.kubernetes.io/name"')"
    kubectl -n "${RL_NS}" label pod "${RL_POD}" "${key}-"
    echo "$(date -u +%H:%M:%SZ) quarantined; removed selector label ${key} (ReplicaSet ${rs})" >> "${RL_EVIDENCE}/notes.txt"
  else
    echo "No ReplicaSet owns the pod: it is not replaced; record its owner in the thread"
    kubectl -n "${RL_NS}" get pod "${RL_POD}" -o jsonpath='{.metadata.ownerReferences}'; echo
  fi
  kubectl cordon "${RL_NODE}"
  echo "$(date -u +%H:%M:%SZ) cordoned ${RL_NODE}" >> "${RL_EVIDENCE}/notes.txt"
  kubectl -n "${RL_NS}" get pods -o wide
}
```

**Expected:** `pod/<pod> labeled` twice, `node/<node> cordoned`, and, within a minute when the block is run again or with `kubectl -n <namespace> get pods -o wide`, a new pod `Running` on another node beside the suspect one, which keeps running. The label removed is the selector's `app.kubernetes.io/instance` for a Helm chart's pods.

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

**Expected:** any flows to or from the pod shown as `DROPPED` (none if it has not tried to connect yet), each container's `restarts` unchanged from before the label and `ready` `true` or `false` (a readiness probe that needs the network may fail, which is harmless), and the liveness probe settings. Note each container's `failureThreshold` × `periodSeconds` in the timeline: a memory capture in step 4 that pauses a process longer than that can fail the probe and restart the container, so capture the process the probe checks first and quickly.

### Step 3: Start the toolkit pod on the node

The toolkit pod (`platform/forensics/toolkit/toolkit-pod.yaml` in this repository) runs the signed image `ghcr.io/russetleaf/rl-forensics`, pinned by digest, on the suspect pod's node with the host's process namespace, a privileged container and `/var` from the host read-only; Kyverno admits it only in `forensics` and only with that digest. Creating it raises `KubeWorkloadCreatedOutsideArgoCD` in `#rl-security`, which is expected: say so in the thread. **Risk:** low. **Reversible:** yes (deleted in step 8).

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  git -C ~/GitHub/russetleaf-gitops show main:platform/forensics/toolkit/toolkit-pod.yaml |
    sed "s/NODE_NAME/${RL_NODE}/" | kubectl create -f -
  kubectl -n forensics wait pod/forensics-toolkit --for=condition=Ready --timeout=120s
  kubectl -n forensics get pod forensics-toolkit -o wide
  echo "$(date -u +%H:%M:%SZ) toolkit pod started on ${RL_NODE}" >> "${RL_EVIDENCE}/notes.txt"
}
```

**Expected:** `pod/forensics-toolkit created`, `pod/forensics-toolkit condition met`, and the pod `Running` on the suspect pod's node. A refusal from Kyverno names the policy: the digest in the local `main` may be older than the one the exception allows, so update the clone's `main` and run the block again.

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

**Memory, network, processes and files** in one run inside the toolkit pod, with the container IDs on its standard input. For each container: its processes (those whose cgroup names the container's ID), a core file of each with `gcore`, which leaves the process running ("unlike after a crash, after gcore finishes its job the program remains running without any change"); then, from the first process's network namespace, its sockets, addresses and routes; the process list with command lines, each process's environment, open files, memory maps and executable; the container's writable layer (the overlay's `upperdir`, read from the container's own mount table); and finally a SHA-256 manifest of everything written. The environment files hold the container's secrets (database and cache passwords), which is why the evidence is kept as personal data and secrets are rotated in step 7.

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  echo "$(date -u +%H:%M:%SZ) capture started" >> "${RL_EVIDENCE}/notes.txt"
  cut -d' ' -f2 "${RL_EVIDENCE}/containers.txt" | kubectl -n forensics exec -i forensics-toolkit -- sh -c '
    cd /evidence
    while read -r cid; do
      [ -n "${cid}" ] || continue
      mkdir -p "${cid}"
      pids="$(grep -l "${cid}" /proc/[0-9]*/cgroup 2>/dev/null | cut -d/ -f3 | sort -n | tr "\n" " ")"
      echo "${cid}: processes ${pids}"
      [ -n "${pids}" ] || { echo "${cid}: NO PROCESSES FOUND"; continue; }
      for p in ${pids}; do
        gcore -o "${cid}/core" "${p}" > "${cid}/gcore.${p}.log" 2>&1 && echo "core.${p} written" || echo "core.${p} FAILED (see gcore.${p}.log)"
      done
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
        tar -C "/host${upper}" -cpf "${cid}/upperdir.tar" . && echo "${cid}: writable layer copied" || echo "${cid}: writable layer FAILED"
      else
        echo "${cid}: writable layer NOT FOUND (${upper})"
      fi
    done
  '
  echo "$(date -u +%H:%M:%SZ) memory, network, processes and writable layers captured" >> "${RL_EVIDENCE}/notes.txt"
}
```

**Expected:** for each container, its process IDs, `core.<pid> written` for each, and `writable layer copied`. `FAILED` for a core file: read its log with `kubectl -n forensics exec forensics-toolkit -- cat /evidence/<container ID>/gcore.<pid>.log`, record it in the timeline, and go on. `NO PROCESSES FOUND` for a running container means it runs under gVisor: use [the gVisor capture](#gvisor-pods).

**The `emptyDir` volumes, the node's packets and kernel log, the pod's objects and the object cache.** The `emptyDir` volumes are under the kubelet's folder for the pod's UID. The packet capture uses the node's interface for the pod (the host side of the pod's `eth0`, found from its peer's interface index) with `talosctl pcap` for 60 seconds, filtering out the Talos API's own traffic on port 50000 as Talos recommends. Packet captures and `dmesg` use the `os:admin` talosconfig, kept only in Bitwarden (step 4.7): the daily `os:reader` one cannot read node files. Check that the Bitwarden CLI is unlocked, as in Checks, step 3 (the status block, and the unlock block only if it prints `Bitwarden LOCKED`), then:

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
  ifname="$(kubectl -n forensics exec forensics-toolkit -- sh -c "
    p=\$(grep -l '${first_cid}' /proc/[0-9]*/cgroup | head -n 1 | cut -d/ -f3)
    i=\$(nsenter -t \"\${p}\" -n cat /sys/class/net/eth0/iflink)
    nsenter -t 1 -n ip -o link | awk -F': ' -v i=\"\${i}\" '\$1 == i { print \$2 }' | cut -d@ -f1
  ")"
  echo "node interface for the pod: ${ifname}"
  bw sync > /dev/null
  bw get notes 'rl-onprem - talosconfig' > /dev/shm/rl-forensics-talosconfig
  [ -s /dev/shm/rl-forensics-talosconfig ] && echo "talosconfig written" || echo "talosconfig EMPTY"
  talosctl --talosconfig /dev/shm/rl-forensics-talosconfig -n "${RL_NODE_IP}" pcap -i "${ifname}" --duration 60s \
    --bpf-filter "$(tcpdump -dd -y EN10MB 'not port 50000')" -o "${RL_EVIDENCE}/${RL_NODE}-${ifname}.pcap"
  talosctl --talosconfig /dev/shm/rl-forensics-talosconfig -n "${RL_NODE_IP}" dmesg > "${RL_EVIDENCE}/${RL_NODE}-dmesg.txt"
  talosctl --talosconfig /dev/shm/rl-forensics-talosconfig -n "${RL_NODE_IP}" containers -k > "${RL_EVIDENCE}/${RL_NODE}-containers.txt"
  rm -f /dev/shm/rl-forensics-talosconfig
  kubectl -n "${RL_NS}" get pod "${RL_POD}" -o yaml > "${RL_EVIDENCE}/pod.yaml"
  kubectl -n "${RL_NS}" get events --field-selector "involvedObject.name=${RL_POD}" -o yaml > "${RL_EVIDENCE}/pod-events.yaml"
  kubectl -n "${RL_NS}" get pod "${RL_POD}" -o jsonpath='{range .status.containerStatuses[*]}{.name}{" "}{.image}{" "}{.imageID}{"\n"}{end}' > "${RL_EVIDENCE}/images.txt"
  ls -la "${RL_EVIDENCE}"
  echo "$(date -u +%H:%M:%SZ) emptyDir, pcap, dmesg, pod objects captured" >> "${RL_EVIDENCE}/notes.txt"
}
```

**Expected:** `emptyDir volumes copied` (or `no emptyDir volumes`), an interface name beginning `lxc`, `talosconfig written`, `talosctl pcap` running for 60 seconds, and the folder listing the `.pcap` file (larger than a few bytes if the pod tried to connect), the `dmesg` and containers files, `pod.yaml`, `pod-events.yaml` and `images.txt`. The talosconfig is deleted in the same block.

**The object cache,** only if the pod could write to it (a production WordPress pod can; staging runs without Valkey, so the block is skipped there): a dump of Valkey with the `admin` ACL user kept for recovery and forensics, whose password is read from the Secret `valkey-users` and given to `valkey-cli` on its standard input, so it never appears on a command line or in the audit log. Reading that Secret raises `KubeUnexpectedSecretRead` (expected; say so in the thread).

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  umask 077
  kubectl -n wordpress get secret valkey-users -o jsonpath='{.data.admin}' | base64 -d |
    kubectl -n wordpress exec -i deploy/valkey -c valkey -- sh -c 'read -r p; VALKEYCLI_AUTH="${p}" REDISCLI_AUTH="${p}" valkey-cli --user admin --no-auth-warning --rdb -' \
    > "${RL_EVIDENCE}/valkey.rdb"
  ls -l "${RL_EVIDENCE}/valkey.rdb"
  echo "$(date -u +%H:%M:%SZ) Valkey dumped" >> "${RL_EVIDENCE}/notes.txt"
}
```

**Expected:** `valkey.rdb` with a size above zero. Valkey has no persistence here, so this file is the only copy of what the cache held.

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

Loki keeps 7 days of application logs, and the `security` tenant (Falco's events, the audit log) 90 days; the audit log is also archived for a year in the Log Archive account (`rl-org-k8s-audit-<suffix>`), so its time range is recorded rather than exported in full. The export runs `logcli` from the workstation through a port-forward to Loki, for the whole retention window up to now: the pod's namespace (application logs, `apps` tenant), and every Falco event and audit event that names the pod (`security` tenant). **Risk:** none (read-only).

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  umask 077
  kubectl -n logging port-forward svc/logging-loki 3100:3100 > /dev/null 2>&1 &
  pf=$!
  sleep 3
  from="$(date -u -d '7 days ago' +%Y-%m-%dT%H:%M:%SZ)"
  to="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  logcli query --addr=http://localhost:3100 --org-id=apps --from="${from}" --to="${to}" --limit=0 --forward --quiet -o jsonl \
    "{namespace=\"${RL_NS}\"}" > "${RL_EVIDENCE}/logs-apps-${RL_NS}.jsonl"
  logcli query --addr=http://localhost:3100 --org-id=security --from="${from}" --to="${to}" --limit=0 --forward --quiet -o jsonl \
    "{job=\"kube-audit\"} |= \"${RL_POD}\"" > "${RL_EVIDENCE}/logs-audit-${RL_POD}.jsonl"
  logcli query --addr=http://localhost:3100 --org-id=security --from="${from}" --to="${to}" --limit=0 --forward --quiet -o jsonl \
    "{priority=~\".+\"} |= \"${RL_POD}\"" > "${RL_EVIDENCE}/logs-falco-${RL_POD}.jsonl"
  kill "${pf}"
  wc -l "${RL_EVIDENCE}"/logs-*.jsonl
  echo "$(date -u +%H:%M:%SZ) logs exported ${from} to ${to}; audit archive range ${from} to ${to}" >> "${RL_EVIDENCE}/notes.txt"
}
```

**Expected:** three files, each with a line count; the application logs above zero. The Hubble flows and DNS records are added once step 6.3 sends them to Loki (see [Left for other steps](#left-for-other-steps)).

### Step 6: Hash and upload the evidence

Close the timeline in `notes.txt` (what was seen, what was done, anything that went wrong), then make the workstation's own manifest of every file and upload the folder to the evidence bucket in the Log Archive account, with the write-only permission set `forensic-upload` (it can write objects and nothing else: no read, no list, no delete). The bucket keeps each object for a year under Object Lock, and the organization trail records every upload.

The AWS sign-in: if `aws sts get-caller-identity --profile rl-logs-forensic-upload` fails, `aws sso login --sso-session russetleaf` opens the AWS access portal, `https://russetleaf.awsapps.com/start`, which asks, in the order it shows them, for the IAM Identity Center user's name and its password, both in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a touch of a YubiKey, its MFA device, and then, if it appears, an approval screen for a client whose name begins with `botocore-client-`, where the operator selects its allow button. The profile `rl-logs-forensic-upload` is russetleaf-log-archive with the `forensic-upload` permission set; the bucket's name is read from OpenTofu's output in `envs/security`, whose `.envrc` reads the state passphrase with `rl-shared-admin` (the same sign-in).

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  aws sts get-caller-identity --profile rl-logs-forensic-upload --query Arn --output text
  direnv exec envs/security sh -c '[ -n "${TF_VAR_state_passphrase}" ]' && echo "state passphrase set"
  bucket="$(direnv exec envs/security tofu -chdir=envs/security output -raw forensic_evidence_bucket)"
  echo "bucket: ${bucket}"
  echo "Finished: $(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "${RL_EVIDENCE}/notes.txt"
  (cd "${RL_EVIDENCE}" && find . -type f ! -name SHA256SUMS -exec sha256sum {} + | sort -k 2 > SHA256SUMS && wc -l SHA256SUMS)
  aws s3 cp "${RL_EVIDENCE}" "s3://${bucket}/${RL_INCIDENT}/" --recursive --only-show-errors --profile rl-logs-forensic-upload &&
    echo "uploaded to s3://${bucket}/${RL_INCIDENT}/"
  echo "${RL_INCIDENT}: manifest $(sha256sum "${RL_EVIDENCE}/SHA256SUMS" | cut -d' ' -f1)"
}
```

**Expected:** an ARN containing `AWSReservedSSO_forensic-upload_`, `state passphrase set`, the bucket `rl-org-forensic-evidence-<suffix>`, the number of files in the manifest, `uploaded to s3://...`, and the line `<incident>: manifest <hash>`. Post that last line and the bucket's name in the incident thread, so the thread holds the manifest's hash outside the bucket too. The time of this message is the drill's end time.

### Step 7: Hand off

In this order, each recorded in the thread:

1. **Personal data:** the [personal data breach runbook](https://docs.russetleaf.dev/runbooks/) (`personal-data-breach.md`, step 5.12). Its 72-hour clock started when the compromise was found, not now.
2. **Credentials:** every Secret the pod's namespace holds and every key the pod could reach are treated as leaked: the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/), and for the in-cluster passwords the rotation job by hand ([`SecretRotationFailed.md`](SecretRotationFailed.md), its Fixes give the command), and WordPress's keys and salts.
3. **The database and content,** if the pod could change them: the WordPress compromise runbook (`wordpress-compromise.md`, step 7.14).
4. **A postmortem** for every SEV1 and SEV2 ([`incident-response.md`](incident-response.md), Related), from the thread's timeline and `notes.txt`.

### Step 8: Clean up and turn the automation back on

Only after step 7 has started the rotations, since the replacement pod still runs with the old Secrets until then. **Risk:** low. **Reversible:** no (the quarantined pod and the copy of the evidence in the toolkit pod are deleted; the uploaded copy stays).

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

2. **Delete the quarantined pod and the toolkit pod, make the node schedulable again, and turn automated sync back on** for the root Application, which restores the other Applications' sync policies from Git within its next sync:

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

    **Expected:** both pods deleted, `node/<node> uncordoned`, `application.argoproj.io/root patched`, and every row with `AUTOMATED` set again, `Synced` and `Healthy`. An Application still without `AUTOMATED` after a few minutes: refresh the root Application in Argo CD and check again.

3. **Delete the local copies and leave `platform-admin`:** the evidence is in the bucket, and the workstation's copy holds personal data and secrets.

    ```bash
    {
      . "${HOME}/.local/state/russetleaf/forensics/current.env"
      rm -rf "${RL_EVIDENCE}" "${HOME}/.local/state/russetleaf/forensics/current.env" "${HOME}/.local/state/russetleaf/forensics/access.env" /dev/shm/rl-forensics-kubeconfig
      ls -la "${HOME}/.local/state/russetleaf/forensics/" /dev/shm | grep -c rl-forensics
      cd ~/GitHub/russetleaf-infra && kubectl oidc-login clean
    }
    ```

    **Expected:** `0`. Then, in the Google Admin console as `<name>-admin@russetleaf.dev` (password from `Google Workspace russetleaf - super admin login`, then a YubiKey touch): **Menu → Directory → Groups**, open `russetleaf-platform-admin@russetleaf.dev`, **Members**, select the daily account, and **Remove member**; confirm in the dialog the screen shows. **Expected:** the daily account is no longer listed. With Dex's one-hour tokens, the role ends within the hour, and at once for this workstation since its cache was cleared. If the break-glass kubeconfig was used, follow its after-use steps in the lost-access runbook (`lost-access.md`, step 4.7).

4. **Close the incident** in the thread, as [`incident-response.md`](incident-response.md) describes.

## gVisor pods

The processes of a gVisor pod (the CI runners, [ADR 1009](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1009-gvisor-sandboxing/)) run inside gVisor's own kernel, so the host's tools see only the sandbox and `gcore` does not reach them. gVisor's own tool, `runsc`, does: `runsc debug --stacks` "collects stack traces while the sandbox is running", and `runsc checkpoint` saves the sandbox's whole state, with "an optional --leave-running flag that allows the container to continue to run after the checkpoint has been made". The toolkit runs the node's own `runsc` in the host's mount namespace (`nsenter -t 1 -m`), with the state directory (`--root`) read from the running `runsc` processes, since gVisor documents it only as "logged to `runsc` logs". Follow steps 1 to 3, then this block instead of step 4's first capture block, then the rest of step 4 from the `emptyDir` block on.

```bash
{
  . "${HOME}/.local/state/russetleaf/forensics/current.env"
  cd ~/GitHub/russetleaf-infra
  uid="$(kubectl -n forensics get pod forensics-toolkit -o jsonpath='{.metadata.uid}')"
  cut -d' ' -f2 "${RL_EVIDENCE}/containers.txt" | kubectl -n forensics exec -i forensics-toolkit -- sh -c "
    root=\$(ps -eo args | grep -o -- '--root=[^ ]*' | sort -u | head -n 1 | cut -d= -f2)
    echo \"runsc root: \${root}\"
    [ -n \"\${root}\" ] || { echo 'STOP: no runsc process found on this node'; exit 1; }
    runsc() { nsenter -t 1 -m -- runsc --root=\"\${root}\" \"\$@\"; }
    runsc list > /evidence/runsc-list.txt 2>&1
    while read -r cid; do
      [ -n \"\${cid}\" ] || continue
      mkdir -p /evidence/\${cid}
      runsc debug --stacks \${cid} > /evidence/\${cid}/runsc-stacks.txt 2>&1 && echo \"\${cid}: stacks written\" || echo \"\${cid}: stacks FAILED\"
      runsc ps \${cid} > /evidence/\${cid}/runsc-ps.txt 2>&1
      host_dir=/var/lib/kubelet/pods/${uid}/volumes/kubernetes.io~empty-dir/evidence/\${cid}/checkpoint
      nsenter -t 1 -m -- mkdir -p \${host_dir}
      runsc checkpoint --image-path=\${host_dir} --leave-running \${cid} > /evidence/\${cid}/runsc-checkpoint.log 2>&1 && echo \"\${cid}: checkpoint written\" || echo \"\${cid}: checkpoint FAILED (see runsc-checkpoint.log)\"
    done
  "
}
```

**Expected:** the `runsc` state directory, then for each container `stacks written` and `checkpoint written`, and the container still running afterwards (`kubectl -n <namespace> get pod <pod>`). A `FAILED` checkpoint is recorded in the timeline with its log, and the stacks and process list are kept as the capture. The writable layer of a gVisor pod is inside the sandbox, in the checkpoint image.

## A suspected node compromise

When the node itself may be compromised (a container escape), capture first, then isolate it. Talos has no shell, signed kernel modules and disks sealed to the node's TPM, so whole-node memory and disk images are not taken ([ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/)); the node's state is read through the Talos API.

1. **After step 4,** with the Bitwarden CLI unlocked as in Checks, step 3, capture the node's processes, connections, services and a support bundle with the `os:admin` talosconfig:

    ```bash
    {
      . "${HOME}/.local/state/russetleaf/forensics/current.env"
      cd ~/GitHub/russetleaf-infra
      export BITWARDENCLI_APPDATA_DIR="${HOME}/.config/Bitwarden CLI RussetLeaf"
      umask 077
      bw get notes 'rl-onprem - talosconfig' > /dev/shm/rl-forensics-talosconfig
      t="talosctl --talosconfig /dev/shm/rl-forensics-talosconfig -n ${RL_NODE_IP}"
      ${t} processes > "${RL_EVIDENCE}/${RL_NODE}-processes.txt"
      ${t} netstat -a -n -p > "${RL_EVIDENCE}/${RL_NODE}-netstat.txt"
      ${t} services > "${RL_EVIDENCE}/${RL_NODE}-services.txt"
      ${t} support --output "${RL_EVIDENCE}/${RL_NODE}-support.zip"
      rm -f /dev/shm/rl-forensics-talosconfig
      ls -la "${RL_EVIDENCE}" | grep "${RL_NODE}"
      echo "$(date -u +%H:%M:%SZ) node state captured" >> "${RL_EVIDENCE}/notes.txt"
    }
    ```

    **Expected:** the four files listed, the support bundle the largest.

2. **Upload** as in step 6.
3. **Disconnect the node's network cable** at the node (`rl-onprem-cp0<n>`'s only network port). etcd keeps its quorum with the other two nodes ([ADR 1020](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1020-three-node-ha-onprem-cluster/)), and the cluster marks the node `NotReady` within about a minute. **Expected:** `kubectl get nodes` shows the node `NotReady` and the other two `Ready`. Record the time in the thread.
4. **Hand off** to the cluster compromise runbook (`cluster-compromise.md`, step 7.14), which decides between reinstalling the node and rebuilding the cluster; the node stays disconnected until then.

## EKS (aws.russetleaf.dev)

Left for Phase 3 [step 5.1c](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/plan/#step-51c-forensic-hold-and-forensics-drill-on-eks): the forensic hold on `demo-down` and the demo safety net, Karpenter's `karpenter.sh/do-not-disrupt` annotation on the node, SSM Session Manager and AVML for the node's memory, the node's EBS snapshot tagged `ForensicHold=true`, and the isolation security group, as [ADR 1045](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1045-container-forensics/)'s table describes. Steps 1 to 8 above apply there unchanged except where that step says.

## Rehearsal

The drill of step 7.13, in staging, then yearly ([exercise program](https://docs.russetleaf.dev/exercises/)): with staging up, send a request to the staging WordPress pod with a unique marker string in its URL; run `kubectl -n wordpress-staging exec <pod> -- sleep 600` (a Falco allow-list alert) and write a file to `/tmp` in the pod; then follow this runbook from Checks, step 1, timing from the Falco alert to the message in the thread that reports the upload. The step's acceptance criteria list what is checked afterwards: the marker in the core files (`grep -a <marker> core.*`), the `sleep` process and the `/tmp` file in the evidence, the `DROPPED` flows, the replacement serving, the quarantine not reverted, every file matching its hash, the refused deletes, `KubeWorkloadCreatedOutsideArgoCD` raised, and the capture repeated on a gVisor runner pod.

## Left for other steps

What this draft cannot settle yet, each to be added by the step named:

- **Step 7.13** itself: the toolkit image and its digest (decision 1 of its spec), the Kyverno exception moved into step 6.1's policies, the evidence bucket and its OpenTofu output `forensic_evidence_bucket`, the two permission sets and the AWS CLI profile names (pending decisions of its spec), `logcli` pinned in `russetleaf-infra`'s `.mise.toml` at Loki's version, and every command checked by the verifier and the drill.
- **Step 6.2** (Argo Rollouts, decisions pending): if WordPress becomes a `Rollout`, whether step 1 also pauses it, and whether step 2's selector label is still the right one to remove.
- **Steps 5.5 and 5.6:** the commands that cancel a running `staging-test` run and hold staging during an incident.
- **Step 6.3:** the Loki queries for Hubble's flows and DNS records, added to step 5.
- **Step 7.1:** the labels Falcosidekick gives Falco's events in Loki, which step 5's Falco query assumes (`priority`).

## Escalation

Declare SEV1 as soon as the capture shows the compromise is real ([`incident-response.md`](incident-response.md)). Escalate to the vendor's security contact for a vulnerability in their product (WordPress, a plugin, an image), and to the cluster compromise runbook (`cluster-compromise.md`, step 7.14) when the node or the cluster's credentials are involved.

## Related

- [`incident-response.md`](incident-response.md), [`KubeWorkloadCreatedOutsideArgoCD.md`](KubeWorkloadCreatedOutsideArgoCD.md) (raised by the toolkit pod)
- `platform/forensics/README.md` in this repository: the namespace, the quarantine policy and the toolkit pod
- The [runbook index](https://docs.russetleaf.dev/runbooks/), and the step 7.13 spec's acceptance criteria

## References

- GDB: ["gcore"](https://sourceware.org/gdb/current/onlinedocs/gdb.html/gcore-man.html), checked 2026-12-28
- Sidero Labs: ["talosctl" CLI reference, v1.14](https://docs.siderolabs.com/talos/v1.14/reference/cli) (`pcap`, its `--bpf-filter` example and the port 50000 advice; `dmesg`, `containers`, `processes`, `netstat`, `support`), checked 2026-12-28
- Sidero Labs: ["Role-based access control (RBAC)"](https://docs.siderolabs.com/talos/v1.13/security/rbac) (`os:reader` "does not include the ability to read files content"), checked 2026-12-28
- Cilium: ["Deny Policies"](https://docs.cilium.io/en/stable/security/policy/deny/), checked 2026-12-28
- Cilium: ["Layer 3 Policies"](https://docs.cilium.io/en/stable/security/policy/layer3/) (the entities), checked 2026-12-28
- Cilium: ["Kubernetes concepts"](https://docs.cilium.io/en/latest/network/kubernetes/concepts/) ("Cilium will always allow all ingress traffic from the local host to each pod"), checked 2026-12-28
- gVisor: ["Debugging"](https://gvisor.dev/docs/user_guide/debugging/) and ["Checkpoint/Restore"](https://gvisor.dev/docs/user_guide/checkpoint_restore/), checked 2026-12-28
- Grafana Loki: ["LogCLI getting started"](https://grafana.com/docs/loki/latest/query/logcli/getting-started/) (`--org-id`, `--limit` 0 "will fetch all entries", `-o jsonl`), checked 2026-12-28
- AWS: ["Uploading and copying objects using multipart upload"](https://docs.aws.amazon.com/AmazonS3/latest/userguide/mpuoverview.html) (the KMS permissions a multipart upload needs), checked 2026-12-28
- AWS: ["Locking objects with Object Lock"](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html), checked 2026-12-27
