# Tenants

> [!WARNING]
> **Draft, not synced.** Built on 2026-12-29 for [Phase 1 step 8.4](https://docs.russetleaf.dev/specs/phase-1/8.4-second-service/) before any tenant exists. Decisions 1 (how a tenant is built), 2 (the second service), 4 (the tenant's RBAC), 5 (the binding's name), 6 (whether the network rule also limits egress), 7 (how the project `staging` is kept out of a tenant's staging namespace) 8 (the naming rule for the annotation key `russetleaf.dev/image-repository`) and 9 (whether the network rule also refuses `fromNodes` and `fromGroups`, built as its recommendation A) are pending the operator; the files follow the build as it stands and mark it PENDING. Under decision 6 the build checks sources only (option A), while the spec recommends B; under decision 7 it keeps the hand-written deny destination and the CI check (option A), while the spec recommends B. The Application `tenants` (`bootstrap/onprem/tenants.yaml`) is not yet written ("Not yet built", below).

Each tenant is one service with two namespaces: `<tenant>` for production and `<tenant>-staging` for step 5.6's staging copy. A tenant gets its own AppProject, ResourceQuota and LimitRange, a read-only RoleBinding for its Workspace group, and two namespaced Kyverno policies, all written as plain Kubernetes objects in Git (spec 8.4, decision 1, option A, PENDING).

## Layout

- `base/`: what every tenant namespace holds. It contains the policies `tenant-image-repository` (images only from the namespace's `russetleaf.dev/image-repository`) and `tenant-network-sources` (network policies admit traffic only from the tenant's own namespaces, `ingress` and `monitoring`), and the RoleBinding `developer-view`, which binds Kubernetes' `view` to a placeholder group that each tenant replaces.
- `<tenant>/`: one folder per tenant (none yet).
- `overlays/onprem/`: the list of tenants on `rl-onprem`, the planned Application's source.
- `tests/policies/`: the Kyverno CLI tests of the two policies, for a test tenant `example`.

## Adding a tenant

A tenant folder holds:

- `kustomization.yaml`, with the resources `namespaces.yaml`, `appproject.yaml`, `production/` and `staging/`;
- `namespaces.yaml`, holding `<tenant>` and `<tenant>-staging`. Each is labeled `env`, the Pod Security labels (`restricted`), `russetleaf.dev/application: "true"`, `russetleaf.dev/tenant: <tenant>` and `russetleaf.dev/own-quota: "true"` (so step 6.1's generated quota leaves it out), and annotated `russetleaf.dev/image-repository: ghcr.io/russetleaf/<repo>` (the key's naming rule is decision 8, PENDING);
- `appproject.yaml`, holding the AppProject `<tenant>`:
    - `sourceRepos`: this repository and the tenant's chart;
    - `destinations`: exactly the two namespaces;
    - no `clusterResourceWhitelist`;
    - a `namespaceResourceBlacklist` with ResourceQuota, LimitRange, Role, RoleBinding, and `kind: "*"` for the groups `kyverno.io` and `policies.kyverno.io` (the API groups in the Kyverno 3.10.0 chart's CRDs);
    - `orphanedResources.warn: true`;
    - the role `developer`, for the group `russetleaf-<tenant>-developer@russetleaf.dev`;
- `production/kustomization.yaml` and `staging/kustomization.yaml`. Each sets `namespace:`, includes `../../base` and its own `quota.yaml` (the ResourceQuota and the LimitRange, with no CPU limit, by [ADR 1026](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1026-cpu-limits/)), and patches the RoleBinding's group to `oidc:russetleaf-<tenant>-developer@russetleaf.dev`.

Then, in the same pull request:

1. Add `- ../../<tenant>` to `overlays/onprem/kustomization.yaml`.
2. Add `- server: https://kubernetes.default.svc` with `namespace: "!<tenant>-staging"` to the AppProject `staging` in `bootstrap/onprem/projects.yaml`, so staging Applications cannot write into the tenant's staging namespace (decision 7, PENDING: this line and the check below depart from the spec's plan, and option B would replace them).
3. Add the tenant's two namespaces to the AppProject `platform`'s destinations, for the Application `tenants`.

`tools/check_tenants.py` (to run in CI, "Not yet built") checks each listed tenant's objects and the deny destination, and fails the pull request on any gap.

## Tests

```bash
kyverno test platform/tenants --remove-color
uv run --no-project --with 'pyyaml==6.0.5' python3 tools/check_tenants.py
```

**Expected:** every Kyverno test `Pass`, and `0 problem(s)`.

## Not yet built

- **The Application `tenants`** (`bootstrap/onprem/tenants.yaml`, project `platform`, no automated sync). The coding agents' permission checks refused writing Argo CD manifests that carry the repository's HTTPS address (step 8.8's ApplicationSet), which every Application here carries, so this one was not attempted. It waits on the operator's permission.
- **The CI steps** in `.github/workflows/ci.yml`: `kyverno test platform/tenants --remove-color` in the `kyverno-test` job, and `tools/check_tenants.py` before the render. The agents' push credential may not change workflow files, so the operator adds them.
- **The first tenant's folder**, once step 8.3's template has created the second service (decision 2, PENDING).
- **The "Cost by tenant" panel**, on step 7.3's OpenCost dashboard (`russetleaf-gitops` #72), after the kube-state-metrics label is read on the live metric.
- **`russetleaf.dev/tenant: wordpress` on `wordpress-staging`**, with step 5.6's namespace (`russetleaf-gitops` #45).
