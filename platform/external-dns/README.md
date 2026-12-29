# platform/external-dns: the origin record of aws.russetleaf.dev

ExternalDNS keeps the record that points at aws.russetleaf.dev's Application Load Balancer, `origin.aws.russetleaf.dev`, in the public Route 53 zone `aws.russetleaf.dev`, in step with the Ingresses on the EKS cluster `rl-use1` ([Phase 3 plan, step 2.2](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/plan/#step-22-aws-only-platform-components)). CloudFront serves the zone's apex and reaches the ALB through the origin record. ExternalDNS runs on AWS only; the on-premises cluster has no ExternalDNS.

The Application `external-dns` (`bootstrap/aws/external-dns.yaml`) installs the chart `external-dns` from `https://kubernetes-sigs.github.io/external-dns/`, with its values in `overlays/aws/values.yaml`, in the namespace `external-dns`.

## Settings

- **`--policy=sync`:** a record is created when an Ingress names it and deleted when the Ingress goes, so deleting the test Ingress removes both the ALB and its record (the step's test).
- **`--domain-filter=origin.aws.russetleaf.dev` with `--aws-zone-match-parent`:** ExternalDNS chooses only names under `origin.aws.russetleaf.dev`, and so leaves the apex and the zone's other records alone. This limit rests on ExternalDNS's own configuration only: with the role as the plan gives it, write access to the whole zone, a misconfiguration or a compromised pod could still change any record in it. Narrowing the role to the origin record and its TXT ownership record `a-origin.aws.russetleaf.dev` with the condition key `route53:ChangeResourceRecordSetsNormalizedRecordNames` is a decision pending the operator for Phase 3 step 1.7 ([russetleaf-docs pull request #507](https://github.com/russetleaf/russetleaf-docs/pull/507)). The zone itself is `aws.russetleaf.dev`, the filter's parent, which ExternalDNS uses only with `--aws-zone-match-parent` ("allows support subdomains within the same zone by using their parent domain", [AWS tutorial](https://kubernetes-sigs.github.io/external-dns/latest/docs/tutorials/aws/)). `--aws-zone-type=public` keeps it to public zones.
- **TXT ownership:** `--registry=txt` with the owner ID `rl-use1`, the cluster's name, so ExternalDNS changes only records whose TXT ownership record it wrote itself, and leaves records made by OpenTofu or by hand alone.
- **Ingresses only:** `--source=ingress`, so the ClusterRole reads Ingresses and nothing else. The ALB comes from an Ingress, and Services of type `LoadBalancer` are refused by the project's Kyverno policies (Phase 1 step 6.1, carried to EKS in Phase 3 step 2.4).

## AWS access

ExternalDNS reaches Route 53 through EKS Pod Identity: the association for the service account `external-dns` in the namespace `external-dns`, and its IAM role, limited to the `aws.russetleaf.dev` zone, are in `russetleaf-infra/envs/aws` (Phase 3 step 1.7). Pod Identity "requires no further steps, nor service account annotations" ([AWS tutorial](https://kubernetes-sigs.github.io/external-dns/latest/docs/tutorials/aws/)), so the values set none, and no AWS key is stored in the cluster.

## What waits for other steps

- **Step 2.1:** the root Application and the AppProjects of `bootstrap/aws/`, and the final sync waves. Until then no cluster syncs `bootstrap/aws/`, and CI renders and checks the Application only. The AWS `platform` AppProject must list the chart's repository, `https://kubernetes-sigs.github.io/external-dns/`, and the namespace `external-dns`.
- **Step 2.4:** the CiliumNetworkPolicy for the namespace and the user-namespace setting shared with the on-premises pods, which wait for their `base/` folders (Phase 1 step 6.3 and step 6.1); the ServiceMonitor is on since monitoring runs on EKS ([the shared platform on AWS](../../docs/aws-shared-platform.md)).

## Checks

`tools/render_manifests.py` renders the Application into `rendered/aws/external-dns.yaml`, which CI's manifests job checks with kubeconform and Checkov like the on-premises Applications. Its two accepted findings are in `.checkov-manifests.baseline`, a JSON file with no room for reasons, so they are recorded here:

- **`CKV_K8S_38`, the service account token is mounted.** Required: ExternalDNS lists and watches Ingresses through the Kubernetes API, which needs the token, and nothing narrower does that. Used only for that: the ClusterRole allows `get`, `list` and `watch` on Ingresses and nothing else (`--source=ingress`). Limited by: no write access to any Kubernetes object, the restricted security context, and Pod Security `restricted` on the namespace.
- **`CKV2_K8S_6`, no NetworkPolicy selects the pod.** Required until step 2.4: the plan puts the cluster-wide baseline and per-component CiliumNetworkPolicies for EKS in step 2.4, so no policy exists for the pod before then. Between step 2.1, the first sync, and step 2.4, the pod runs without a pod-level policy, and these controls limit it: inbound, the pod serves only its health and metrics port, 7979, read-only, on a ClusterIP Service with no Ingress or load balancer; it runs as UID 65532 with a read-only root filesystem, all capabilities dropped, no privilege escalation and `RuntimeDefault` seccomp, under Pod Security `restricted`; outbound, the VPC's Route 53 Resolver DNS Firewall allow-list (step 1.3) refuses lookups of any domain outside it; in AWS, the Pod Identity role reaches Route 53 in the `aws.russetleaf.dev` zone only (step 1.7), and in Kubernetes the ClusterRole reads Ingresses only. The demo cluster runs only for the length of a demo. Step 2.4 removes this entry when it adds the policy.

## References

- ExternalDNS: ["AWS"](https://kubernetes-sigs.github.io/external-dns/latest/docs/tutorials/aws/) (EKS Pod Identity, the IAM policy, `--aws-zone-match-parent`, `--policy=sync`) and ["Flags"](https://kubernetes-sigs.github.io/external-dns/latest/docs/flags/), read 2026-12-29 at v0.24.0
- ExternalDNS source, v0.24.0: `provider/aws/aws.go` (a zone that does not match the domain filter is kept only with `--aws-zone-match-parent`, when it is the filter's parent), read 2026-12-29
