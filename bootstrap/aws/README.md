# bootstrap/aws: the folder the AWS root application syncs

The root Application of `rl-use1`, the EKS cluster of the on-demand AWS demo stack, syncs this folder ([Phase 3 step 1.8](https://docs.russetleaf.dev/specs/phase-3/1.8-argo-cd-on-eks/)). At every `demo-up`, `russetleaf-infra` installs Argo CD with OpenTofu's Helm provider, with the values in `platform/argocd/overlays/onprem/values.yaml` and, on top of them, `platform/argocd/overlays/aws/values.yaml` (the `[aws]` prefix of the messages to `#rl-deploys` and of the orphaned-resource warnings to `#rl-security`, the links' address `https://localhost:8080` in place of the on-premises one, and the `cluster: rl-use1` label), writes the Slack token's Secret `argocd-notifications-secret` from Secrets Manager, and creates the root Application, in the `default` project (as `envs/onprem` renders it for a fresh bootstrap) until step 2.1's files here move it to `bootstrap`, with automatic sync. Whether Argo CD's server serves TLS itself on AWS is decision 1 of the step 1.8 spec, pending the operator.

The folder is empty until Phase 3 step 2.1, which adds the root Application and the AppProjects as files here, so Argo CD manages them from Git as on premises ([bootstrap/onprem](../onprem/README.md)), and one Application per component, in sync-wave order. Until then, the root Application syncs nothing and the components it lists in step 2.1 are missing, as step 1.8's test expects.

There is no public endpoint for Argo CD on AWS: its Service stays `ClusterIP`, and the UI is reached through the Kubernetes API with the view or edit access entries of Phase 3 step 1.4:

```bash
kubectl --context rl-use1 -n argocd port-forward svc/argocd-server 8080:443
```

The UI is then at `https://localhost:8080`, the address the notifications link to.
