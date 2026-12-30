# Talos hardening and the CIS benchmark

How the on-premises cluster, `rl-onprem` (Talos v1.14.8, Kubernetes 1.36.8), meets the CIS Kubernetes Benchmark, and the `talosctl` and `kubectl` checks that show it. kube-bench runs the benchmark itself, CIS 1.10, monthly on every node and after every upgrade ([`platform/kube-bench/README.md`](../platform/kube-bench/README.md)), with Sidero Labs' skip list for Talos; this page covers what that list skips and the component settings of [ADR 1031](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1031-kubernetes-component-hardening/) and [ADR 1035](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1035-platform-security/). Phase 1 [step 7.2](https://docs.russetleaf.dev/specs/phase-1/7.2-trivy-kubescape-hardening/) writes it.

> [!IMPORTANT]
> **Draft of 2026-12-29.** The checks are written; their results are recorded on the cluster in step 7.2, in the **Result** column of each table, with the date. Every command waits for a check by the verifier against the Talos v1.14 documentation before it is run ("For the verifier" in the step 7.2 spec). Where a result differs from the **Expected**, the difference goes to the operator before anything here is changed. Talos v1.14.9 and v1.15.0 are out; whether the cluster moves from v1.14.8 before the checks run is the step 7.2 spec's call.

## How Talos meets the benchmark

Talos is built to the benchmark's intent rather than configured to it. Sidero Labs' page ["Talos default hardening and CIS compliance"](https://docs.siderolabs.com/talos/v1.14/security/talos-default-hardening-and-cis-compliance) lists the defaults this cluster keeps:

- **The host:** no SSH, no interactive shell, an immutable root file system, no package manager, and management only through Talos's API (`apid`, port 50000), authenticated with mutual TLS.
- **Pod security:** Pod Security Admission on, enforcing `baseline` in every namespace without its own labels, and auditing and warning at `restricted`; the project's namespaces set their own levels ([ADR 1031](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1031-kubernetes-component-hardening/)).
- **The API server:** anonymous authentication off, no static token file, and only the Node and RBAC authorizers; audit logging at the `Metadata` level, which `russetleaf-infra/envs/onprem/talos.tf` extends with request bodies for RBAC changes, `exec` and `attach`.
- **Secrets at rest:** encrypted in etcd with a `secretbox` provider whose key Talos generates with the cluster's secrets.
- **The kubelet:** anonymous authentication off, `Webhook` authorization, the read-only port 0 (off), TLS 1.3 as the minimum, and serving-certificate rotation, which `talos.tf` turns into certificates signed by the cluster's CA (`serverTLSBootstrap`).
- **The kernel:** hardening boot parameters (`slab_nomerge`, `pti=on`, `init_on_alloc=1`), module signature enforcement, and no writes to `/proc/<pid>/mem`.

The project adds, in `russetleaf-infra/envs/onprem/talos.tf`: disk encryption (LUKS2, keys sealed to the TPM, refused unless Secure Boot is on) for the `STATE` and `EPHEMERAL` partitions and the local-path volume; the host firewall; profiling off in the scheduler's configuration file (CIS 1.4.1); and the controller manager and scheduler kept on `127.0.0.1` (CIS 1.3.7 and 1.4.2). **The machine configuration must never override the API server's authorization configuration** (no custom authorization configuration file, no ABAC policy file, no `--authorization-mode`): the checks below would show it, and kube-bench skips 1.2.6 to 1.2.8 on Talos.

## Before running the checks

The checks run from the workstation with the WireGuard tunnel up and the operator's talosconfig and kubeconfig, which `russetleaf-infra/envs/onprem` writes. Every command is read-only. The nodes are `rl-onprem-cp01` (`10.10.0.11`), `rl-onprem-cp02` (`10.10.0.12`) and `rl-onprem-cp03` (`10.10.0.13`), and the control-plane checks run on each of them, since every node is a control-plane node.

```bash
nmcli connection up rl-onprem-vpn
talosctl -n 10.10.0.11 version
kubectl get nodes
```

**Expected:** the tunnel is active; `talosctl version` prints a `Server` section with `Tag: v1.14.8`; `kubectl get nodes` lists the three nodes as `Ready`.

## What kube-bench skips on Talos

kube-bench looks for the files and processes where kubeadm puts them, and Talos does not, so Sidero Labs skips these checks; kube-bench prints them as `[INFO]`. Each is met by Talos's design, or checked here instead. The titles are kube-bench's, from `cfg/cis-1.10/master.yaml` and `node.yaml` at v0.17.0.

| Checks | Title (shortened) | How Talos meets it | Checked by |
|---|---|---|---|
| 1.1.1 to 1.1.8 | The API server's, controller manager's, scheduler's and etcd's pod specification files: permissions 600, owner `root:root` | Talos generates the static pods from its own resources (`StaticPods.kubernetes.talos.dev`) inside its read-only system; there is no manifest file on a writable path, and no shell or SSH to change one | [Control-plane arguments](#control-plane-arguments): the generated pods' arguments |
| 1.1.11, 1.1.12 | The etcd data directory: permissions 700, owner `etcd:etcd` | etcd's data is in `/var/lib/etcd` on the encrypted `EPHEMERAL` partition, reachable only through Talos's API, which has no file-write call | [Disk encryption](#disk-encryption) |
| 1.1.13 to 1.1.18 | `admin.conf`, `super-admin.conf`, `scheduler.conf` and `controller-manager.conf`: permissions 600, owner `root:root` | Talos has no `admin.conf`; administrators get a kubeconfig from `talosctl kubeconfig`, and the components' kubeconfigs are generated into the read-only system | Talos's design; no file to read |
| 1.1.19 | The Kubernetes PKI directory and files: owner `root:root` | The cluster's CAs and keys are in Talos's secrets, generated by OpenTofu's `talos_machine_secrets` and kept in Bitwarden; on the node, in the read-only system | Talos's design; the CA rotation runbook, `docs/runbooks/rotate-cluster-ca.md` (step 7.2, planned) |
| 1.2.5 | `--kubelet-certificate-authority` set | Set by step 6.1's Talos window (project review finding 4b, "keep"), with the kubelets' serving certificates signed by the cluster's CA | [Control-plane arguments](#control-plane-arguments) |
| 1.2.6 to 1.2.8 | Authorization mode not `AlwaysAllow`, includes `Node` and `RBAC` | Talos passes a structured authorization configuration (`--authorization-config`) with only the Node and RBAC authorizers, so kube-bench does not find `--authorization-mode` | [API server authorization](#api-server-authorization) |
| 4.1.1 | The kubelet service file: permissions 600 | Talos runs the kubelet as its own service, with no systemd unit file | Talos's design; no file to read |
| 4.1.5, 4.1.6 | The kubelet's kubeconfig: permissions 600, owner `root:root` | Generated by Talos into its read-only system | Talos's design; no file to read |
| 4.1.9, 4.1.10 | The kubelet's configuration file: permissions 600, owner `root:root` | `/etc/kubernetes/kubelet.yaml` (the path to be confirmed with `talosctl ls`), generated by Talos from the machine configuration | [The kubelet on each node](#the-kubelet-on-each-node): its contents |
| 4.2.1 | Kubelet anonymous authentication off | Talos's default (`authentication.anonymous.enabled: false`) | [The kubelet on each node](#the-kubelet-on-each-node), and an anonymous request that must return `401` |
| 4.2.2 | Kubelet authorization not `AlwaysAllow` | Talos's default (`authorization.mode: Webhook`) | [The kubelet on each node](#the-kubelet-on-each-node) |
| 4.2.3 | Kubelet client CA file set | Talos's default (`authentication.x509.clientCAFile`) | [The kubelet on each node](#the-kubelet-on-each-node) |

## Control-plane arguments

The arguments Talos gives the API server, the controller manager and the scheduler, read from the static pods it generates, on each node:

```bash
for node in 10.10.0.11 10.10.0.12 10.10.0.13; do
  echo "== ${node}"
  talosctl -n "${node}" get staticpods kube-apiserver -o yaml | grep -E -- '- --(authorization-config|authorization-mode|anonymous-auth|enable-admission-plugins|disable-admission-plugins|encryption-provider-config|kubelet-certificate-authority|profiling|tls-min-version)'
  talosctl -n "${node}" get staticpods kube-controller-manager -o yaml | grep -E -- '- --(bind-address|profiling|use-service-account-credentials|feature-gates|root-ca-file|service-account-private-key-file)'
  talosctl -n "${node}" get staticpods kube-scheduler -o yaml | grep -E -- '- --(bind-address|profiling|config)'
done
```

| Component | Setting | Expected | Result |
|---|---|---|---|
| kube-apiserver | Authorization | `--authorization-config=...`, and no `--authorization-mode` | Not yet recorded |
| kube-apiserver | Anonymous authentication | `--anonymous-auth=false` | Not yet recorded |
| kube-apiserver | Secrets at rest | `--encryption-provider-config=...` present (the file holds the key, so it is never read; kube-bench checks 1.2.27 and 1.2.28 run) | Not yet recorded |
| kube-apiserver | Kubelet serving certificates | `--kubelet-certificate-authority=...` (after step 6.1's Talos window) | Not yet recorded |
| kube-apiserver | Profiling | `--profiling=false` | Not yet recorded |
| kube-controller-manager | Local binding | `--bind-address=127.0.0.1` | Not yet recorded |
| kube-controller-manager | Per-controller credentials | `--use-service-account-credentials=true` | Not yet recorded |
| kube-controller-manager | Profiling | `--profiling=false` | Not yet recorded |
| kube-controller-manager | Kubelet certificate rotation | no `RotateKubeletServerCertificate=false` in `--feature-gates` (the feature is on by default) | Not yet recorded |
| kube-scheduler | Local binding | `--bind-address=127.0.0.1` | Not yet recorded |
| kube-scheduler | Profiling | `--config=...` present, with `enableProfiling: false` in it (`talos.tf`'s `KubeSchedulerConfig`; the scheduler ignores `--profiling` when it has a configuration file) | Not yet recorded |

## Admission plugins

The enabled admission plugins, from the API server's `--enable-admission-plugins` above ([ADR 1035](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1035-platform-security/)). Kubernetes 1.36 turns on its default set whatever the flag lists, and the flag adds to it; the plugins below must be on, and `AlwaysAdmit` must not appear.

| Plugin | Expected | Result |
|---|---|---|
| `NodeRestriction` | On | Not yet recorded |
| `PodSecurity` | On | Not yet recorded |
| `ValidatingAdmissionWebhook`, `MutatingAdmissionWebhook`, `ValidatingAdmissionPolicy` | On (Kubernetes' defaults) | Not yet recorded |
| `AlwaysAdmit` | Absent | Not yet recorded |
| `DenyServiceExternalIPs`, `EventRateLimit`, `AlwaysPullImages` | As the step 7.2 spec's decision 1 sets (pending the operator) | Not yet recorded |

## API server authorization

Only the Node and RBAC authorizers, from the structured authorization configuration Talos writes, on each node. The file's path, `/system/config/kubernetes/kube-apiserver/authorization-config.yaml`, is to be confirmed with `talosctl ls` on a node before the check is run (the first line of the loop lists its folder); no Talos page that names it was found.

```bash
for node in 10.10.0.11 10.10.0.12 10.10.0.13; do
  echo "== ${node}"
  talosctl -n "${node}" ls /system/config/kubernetes/kube-apiserver
  talosctl -n "${node}" read /system/config/kubernetes/kube-apiserver/authorization-config.yaml
done
```

**Expected:** on each node, an `AuthorizationConfiguration` whose `authorizers` list has exactly two entries, `type: Node` and `type: RBAC`, and no `AlwaysAllow`, `ABAC` or `Webhook` entry.

**Result:** not yet recorded.

## The kubelet on each node

The kubelet's configuration, and an anonymous request to its API, on all three nodes. The file's path, `/etc/kubernetes/kubelet.yaml`, is to be confirmed with `talosctl ls` on a node before the check is run (the first line of the loop lists its folder); no Talos page that names it was found.

```bash
for node in 10.10.0.11 10.10.0.12 10.10.0.13; do
  echo "== ${node}"
  talosctl -n "${node}" ls /etc/kubernetes
  talosctl -n "${node}" read /etc/kubernetes/kubelet.yaml | grep -E -A3 '^(authentication|authorization):|readOnlyPort|rotateCertificates|serverTLSBootstrap|tlsMinVersion|seccompDefault'
  echo "anonymous /pods: $(curl -sk -o /dev/null -w '%{http_code}' "https://${node}:10250/pods")"
  curl -s --connect-timeout 3 -o /dev/null "http://${node}:10255/" && echo "10255 OPEN" || echo "10255 closed (curl exit $?)"
done
```

| Setting | Expected on each node | Result |
|---|---|---|
| `authentication.anonymous.enabled` | `false` | Not yet recorded |
| `authentication.webhook.enabled` | `true` | Not yet recorded |
| `authentication.x509.clientCAFile` | a path (CIS 4.2.3) | Not yet recorded |
| `authorization.mode` | `Webhook` | Not yet recorded |
| `readOnlyPort` | `0`, or absent (the kubelet's default is 0 when unset) | Not yet recorded |
| `rotateCertificates` and `serverTLSBootstrap` | `true` | Not yet recorded |
| `tlsMinVersion` | `VersionTLS13` | Not yet recorded |
| The seccomp default | `seccompDefault: true`, or absent with Talos's `defaultRuntimeSeccompProfileEnabled` in the machine configuration (a protected kubelet field, `talos.tf`) | Not yet recorded |
| Anonymous request to 10250 `/pods` | `401` | Not yet recorded |
| Port 10255 | `10255 closed` | Not yet recorded |

## Disk encryption

The encrypted partitions, on each node:

```bash
for node in 10.10.0.11 10.10.0.12 10.10.0.13; do
  echo "== ${node}"
  talosctl -n "${node}" get volumestatus
  for volume in STATE EPHEMERAL u-local-path-provisioner; do
    echo "${volume}: $(talosctl -n "${node}" get volumeconfig "${volume}" -o yaml | grep -E '^ +provider:')"
  done
done
```

**Expected:** on each node, `get volumestatus` lists `STATE`, `EPHEMERAL` and `u-local-path-provisioner` in phase `ready` (its columns are the type, phase, location and size, with no encryption column); each volume's line then shows `provider: luks2`, from the `VolumeConfig` resource's `spec.encryption.provider` (Sidero Labs, ["Disk management resources"](https://docs.siderolabs.com/talos/v1.14/configure-your-talos-cluster/storage-and-disk-management/disk-management/resources)). Talos names a user volume `u-<name>`.

**Result:** not yet recorded.

## The host firewall

The rules in `talos.tf` drop each control port unless the source is in its allowed subnets: Talos's API (50000) admits only the server subnet and WireGuard clients, never pods. The test is a connection from a pod to another node's port 50000, which must time out, in a temporary namespace named as the [naming standard](https://docs.russetleaf.dev/standards/naming/) sets for a pod that tests the nodes:

```bash
kubectl create namespace firewall-test
kubectl -n firewall-test run firewall-test --restart=Never --rm -i \
  --image=docker.io/library/busybox:1.38.0@sha256:850f8d5ddea5167d5818f023fbbf809d9dcffc9d3c844e597e26b27b401ab7d5 \
  --overrides='{"spec":{"securityContext":{"runAsNonRoot":true,"runAsUser":65534,"seccompProfile":{"type":"RuntimeDefault"}},"containers":[{"name":"firewall-test","image":"docker.io/library/busybox:1.38.0@sha256:850f8d5ddea5167d5818f023fbbf809d9dcffc9d3c844e597e26b27b401ab7d5","command":["wget","-T","5","-O","/dev/null","http://10.10.0.13:50000/"],"securityContext":{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]}}}]}}'
kubectl delete namespace firewall-test
```

**Expected:** `wget: download timed out`, not a refused or reset connection, which would mean the packet reached the port; the namespace is deleted. If the pod happens to run on `rl-onprem-cp03`, repeat with `10.10.0.11` in the command.

**Result:** not yet recorded.

## References

- Sidero Labs: ["Talos default hardening and CIS compliance"](https://docs.siderolabs.com/talos/v1.14/security/talos-default-hardening-and-cis-compliance) (the defaults, kube-bench's method and skip lists), read on 2026-12-29
- Sidero Labs: ["Disk Encryption"](https://docs.siderolabs.com/talos/v1.14/configure-your-talos-cluster/storage-and-disk-management/disk-encryption), ["Disk management resources"](https://docs.siderolabs.com/talos/v1.14/configure-your-talos-cluster/storage-and-disk-management/disk-management/resources) (`VolumeConfig` and `VolumeStatus`, read on 2026-12-29) and ["Ingress Firewall"](https://docs.siderolabs.com/talos/v1.14/networking/ingress-firewall)
- kube-bench: [`cfg/cis-1.10` at v0.17.0](https://github.com/aquasecurity/kube-bench/tree/v0.17.0/cfg/cis-1.10) (the check titles)
- Kubernetes: ["Admission Control in Kubernetes"](https://kubernetes.io/docs/reference/access-authn-authz/admission-controllers/) and ["Authorization"](https://kubernetes.io/docs/reference/access-authn-authz/authorization/)
