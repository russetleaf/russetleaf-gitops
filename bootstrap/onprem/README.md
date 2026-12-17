# bootstrap/onprem: the folder the root application syncs

The root Application of the on-premises cluster `rl-onprem` syncs this folder ([Phase 1 step 3.1](https://docs.russetleaf.dev/specs/phase-1/3.1-gitops-argocd/)). At a fresh bootstrap, Talos applies the root Application, Cilium and Argo CD as inline manifests from `russetleaf-infra/envs/onprem` ([ADR 1039](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1039-bootstrap-through-talos-inline-manifests/)); Argo CD then adopts them from the files here, and they are handed over from Talos by Talos's documented procedure.

- `root.yaml`: the root Application, which manages this folder, itself included, in the `bootstrap` project.
- `projects.yaml`: the AppProjects `bootstrap`, `platform`, `apps` and `staging`, each limited to its repositories, namespaces and resource kinds, with warnings for orphaned resources.
- One file per component: an Application, in sync-wave order (Cilium first, then Argo CD, then the rest). A chart is a multi-source Application (the chart from its repository, the values from `platform/<component>/overlays/onprem/values.yaml` in this repo); plain manifests are a Kustomize overlay (`platform/<component>/overlays/onprem/` or `apps/<component>/overlays/onprem/`), which may build on an upstream folder pinned to a release tag, as `platform/storage/` does.

Cilium syncs only by hand, since a broken networking change would stop Argo CD from syncing its revert; everything else syncs automatically. The Cilium and Argo CD values files are also what `envs/onprem` renders for a fresh bootstrap, so the two never differ.
