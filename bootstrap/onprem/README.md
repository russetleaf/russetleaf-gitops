# bootstrap/onprem: the folder the root application syncs

The root Application of the on-premises cluster `rl-onprem` points here: Talos applies it as an inline manifest when the cluster starts, from `russetleaf-infra/envs/onprem` ([Phase 1 step 2.2](https://docs.russetleaf.dev/phase-1-russetleaf-dev/plan/#step-22-talos-cluster-three-control-plane-nodes), [ADR 1039](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1039-bootstrap-through-talos-inline-manifests/)), and Argo CD syncs every manifest in this folder.

Until step 3.1 the folder holds no manifests, so the root Application syncs nothing. Step 3.1 adds the Applications that hand Cilium and Argo CD over to Argo CD, and the ones for the platform's other components.
