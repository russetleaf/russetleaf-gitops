# platform/external-dns: the origin record of aws.russetleaf.dev

ExternalDNS keeps the record that points at aws.russetleaf.dev's Application Load Balancer, `origin.aws.russetleaf.dev`, in the public Route 53 zone `aws.russetleaf.dev`, in step with the Ingresses on the EKS cluster `rl-use1` ([Phase 3 plan, step 2.2](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/plan/#step-22-aws-only-platform-components)). CloudFront serves the zone's apex and reaches the ALB through the origin record. ExternalDNS runs on AWS only; the on-premises cluster has no ExternalDNS.

The Application `external-dns` (`bootstrap/aws/external-dns.yaml`) installs the chart `external-dns` from `https://kubernetes-sigs.github.io/external-dns/`, with its values in `overlays/aws/values.yaml`, in the namespace `external-dns`.

## Settings

- **`--policy=sync`:** a record is created when an Ingress names it and deleted when the Ingress goes, so deleting the test Ingress removes both the ALB and its record (the step's test).
- **`--domain-filter=origin.aws.russetleaf.dev` with `--aws-zone-match-parent`:** ExternalDNS manages only names under `origin.aws.russetleaf.dev`, never the apex or any other record in the zone. The zone itself is `aws.russetleaf.dev`, the filter's parent, which ExternalDNS uses only with `--aws-zone-match-parent` ("allows support subdomains within the same zone by using their parent domain", [AWS tutorial](https://kubernetes-sigs.github.io/external-dns/latest/docs/tutorials/aws/)). `--aws-zone-type=public` keeps it to public zones.
- **TXT ownership:** `--registry=txt` with the owner ID `rl-use1`, the cluster's name, so ExternalDNS changes only records whose TXT ownership record it wrote itself, and leaves records made by OpenTofu or by hand alone.
- **Ingresses only:** `--source=ingress`, so the ClusterRole reads Ingresses and nothing else. The ALB comes from an Ingress, and Services of type `LoadBalancer` are refused by the project's Kyverno policies (Phase 1 step 6.1, carried to EKS in Phase 3 step 2.4).

## AWS access

ExternalDNS reaches Route 53 through EKS Pod Identity: the association for the service account `external-dns` in the namespace `external-dns`, and its IAM role, limited to the `aws.russetleaf.dev` zone, are in `russetleaf-infra/envs/aws` (Phase 3 step 1.7). Pod Identity "requires no further steps, nor service account annotations" ([AWS tutorial](https://kubernetes-sigs.github.io/external-dns/latest/docs/tutorials/aws/)), so the values set none, and no AWS key is stored in the cluster.

## What waits for other steps

- **Step 2.1:** the root Application and the AppProjects of `bootstrap/aws/`, and the final sync waves. Until then no cluster syncs `bootstrap/aws/`, and CI renders and checks the Application only. The AWS `platform` AppProject must list the chart's repository, `https://kubernetes-sigs.github.io/external-dns/`, and the namespace `external-dns`.
- **Step 2.4:** the ServiceMonitor (off until the Prometheus Operator's CRDs exist on `rl-use1`), the CiliumNetworkPolicy for the namespace, and the user-namespace setting shared with the on-premises pods.

## Checks

`tools/render_manifests.py` renders the Application into `rendered/aws/external-dns.yaml`, which CI's manifests job checks with kubeconform and Checkov like the on-premises Applications. Its two accepted findings are in `.checkov-manifests.baseline`: `CKV_K8S_38`, since ExternalDNS reads Ingresses through the Kubernetes API with its service account token, and `CKV2_K8S_6`, the missing NetworkPolicy, which step 2.4 adds.

## References

- ExternalDNS: ["AWS"](https://kubernetes-sigs.github.io/external-dns/latest/docs/tutorials/aws/) (EKS Pod Identity, the IAM policy, `--aws-zone-match-parent`, `--policy=sync`) and ["Flags"](https://kubernetes-sigs.github.io/external-dns/latest/docs/flags/), read 2026-12-29 at v0.24.0
- ExternalDNS source, v0.24.0: `provider/aws/aws.go` (a zone that does not match the domain filter is kept only with `--aws-zone-match-parent`, when it is the filter's parent), read 2026-12-29
