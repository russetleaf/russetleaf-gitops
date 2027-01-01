# Kyverno's policies

> [!WARNING]
> **Not yet checked by the verifier.** Written on 2026-12-28 with the step 6.1 build, before Kyverno runs on `rl-onprem`; the commands below have not been run against the cluster.

The `kyverno-policies` Application ([Phase 1 step 6.1](https://docs.russetleaf.dev/specs/phase-1/6.1-kyverno/)) installs the cluster's admission policies, written in Kyverno v1.20's CEL policy types, their exceptions, and the `ValidatingAdmissionPolicy` backstop. Kyverno itself is the `kyverno` Application (`platform/kyverno/`), a sync wave earlier.

## Layout

- `library/`: policies copied unchanged from Kyverno's policy library (its `release-1.20` branch), with their `kyverno test` suites (`.kyverno-test*/`) and the library's Apache License 2.0 (`library/LICENSE`). `library/kustomization.yaml` lists them: Pod Security as one policy per control (13 for `baseline`, 7 for `restricted`), and the library's rules for tags, resources, read-only root file systems, NodePort and LoadBalancer Services, secrets in environment variables, service-account tokens, and RBAC. The objects keep the library's names, which for some differ from their folder: `restrict-nodeport` (folder `restrict-node-port`), `require-requests-limits` (`require-pod-requests-limits`), `secrets-not-from-env-vars` (`disallow-secrets-from-env-vars`), `no-loadbalancer-service` (`restrict-loadbalancer`).
- `base/project/`: the project's own policies (`<subject>-<rule>`) and the library's that are adapted (`require-labels`, `require-probes`, `restrict-image-registries`, `unique-ingress-paths`, under the library's names, each saying what changed).
- `base/exceptions/`: the `PolicyException`s, in the `kyverno` namespace, one or two per workload (`<workload>-<policy group>`), each naming the policies it exempts from and, through `allowedValues`, `images` or compensating `validations`, exactly what the workload may do.
- `base/backstop/`: the hand-written `ValidatingAdmissionPolicy` objects and bindings (`backstop-<rule>`), evaluated by the API server with no webhook, so they hold when Kyverno is down (spec 6.1, decision 4A).
- `base/patches/`: what every policy shares until the audit week ends: `validationActions: [Audit]`, `failurePolicy: Fail`, a 5-second webhook timeout (15 seconds for the image policies, in their own files), the namespaces Kyverno never sees (`kube-system`, `kyverno`, `argocd`), and, for five `restricted` controls, only the namespaces that enforce `restricted`.
- `tests/`: the project's `kyverno test` suites, a passing and a failing example per policy.
- `overlays/onprem/`: the Application's source.

## Tests

CI's `kyverno-test` job runs every suite under this folder, the library's and the project's, with the Kyverno CLI at the engine's version (`.mise.toml`). To run them locally, from the repository's root:

```bash
mise install aqua:kyverno/kyverno
kyverno test platform/kyverno-policies --remove-color
```

**Expected:** every test `Pass` and a summary with no failures. The image suites (`tests/images/`) reach `ghcr.io`, `quay.io` and Sigstore's public services.

`kyverno test` counts a resource that a backstop binding's `matchResources` leaves out as a passed test, so a narrowed binding would still pass `tests/backstop/`. `tools/check_backstop_bindings.py` checks the backstop instead: each policy matches every kind and operation its rule is about; each has exactly one binding with the same name and `Audit` or `Deny`; neither the policy nor the binding is narrowed by a namespace or object selector, `excludeResourceRules`, `resourceNames`, a scope or `matchPolicy: Exact`; no policy has `matchConditions`, a `failurePolicy` other than `Fail` (unset is `Fail`) or a `paramKind`; and no binding has a `paramRef`. A selector with no `matchLabels` entries and no `matchExpressions` matches everything and passes; any other selector fails, even one that matches every namespace today, since a label changed later would narrow it. Its unit tests run it on `base/backstop/` in CI's "Test the tools" step. To run it on the rendered Application, from the repository's root:

```bash
mkdir -p rendered
kustomize build platform/kyverno-policies/overlays/onprem > rendered/kyverno-policies.yaml
python3 tools/check_backstop_bindings.py --rendered rendered
```

**Expected:** `check_backstop_bindings: 0 problem(s)`. A pull request that narrows a backstop on purpose changes the tool's `EXPECTED` list in the same change, where the review sees it.

## Before the first sync

Merging the branch that adds these Applications is the apply: the root Application syncs `bootstrap/onprem` automatically, so the merge is a production change ([ADR 1063](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1063-change-management/)), merged only as the operator decides and in its change window. Audit mode does not make the first sync harmless. These take effect at once:

- **The two `MutatingPolicy` objects**, since a mutation has no audit mode: `pod-service-account-token` turns off the token of new Pods whose ServiceAccount is not on its allow-list, and `pod-default-labels` adds the `env` label.
- **The `GeneratingPolicy` `namespace-quota`**, with `generateExisting`, creates a `ResourceQuota` and a `LimitRange` in every application namespace that already exists, `wordpress` included: a new Pod that would pass the quota's totals is refused, and a container with no requests gets the LimitRange's defaults.
- **`failurePolicy: Fail` on every webhook**, Audit or not: when Kyverno cannot answer in time, the request is refused. The image policies call the registries and Sigstore's public services with a 15-second timeout, so a slow registry or transparency log refuses the Pod even though the policy only audits.

The two `MutatingPolicy` objects need the most care. `pod-service-account-token` turns off the service-account token of every new Pod whose ServiceAccount is not on its allow-list, so check the list against the running cluster first: every ServiceAccount whose pods mount a token, outside the namespaces Kyverno never sees, should either be on the list or not need the Kubernetes API.

```bash
kubectl get pods --all-namespaces -o json \
  | jq -r '.items[] | select(.metadata.namespace | IN("kube-system", "kyverno", "argocd") | not)
      | select(.spec.automountServiceAccountToken != false)
      | "\(.metadata.namespace)/\(.spec.serviceAccountName // "default")"' \
  | sort -u
```

**Expected:** each line either appears in `base/project/pod-service-account-token.yaml`'s list or belongs to a workload that does not call the API (Alertmanager, Valkey, MariaDB, WordPress). Add any other to the list, with its reason, before the sync.

## Moving a policy to enforce

After the audit week (spec 6.1, "Rollout to enforce"), each policy moves to `Deny` in its own pull request, once Policy Reporter shows no unexplained violation for it: add a patch to `base/kustomization.yaml`, after the shared ones, that targets the policy by name and sets `validationActions` to `[Deny]`, and update its test if it changes. The backstop's bindings move last, by changing their own `validationActions` to `[Deny]`.

## Updating the library copy

With a new Kyverno minor version (the `kyverno` group in `renovate.json`), copy the same folders from the library's matching `release-1.<minor>` branch over `library/`, read the diff, keep `library/kustomization.yaml`, and note the new commit in its header.
