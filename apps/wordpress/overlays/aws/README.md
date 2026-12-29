# WordPress on rl-use1

aws.russetleaf.dev, deployed by the Application `wordpress` ([`bootstrap/aws/wordpress.yaml`](../../../../bootstrap/aws/wordpress.yaml)) from the same `russetleaf-wordpress` chart and image as russetleaf.dev, with the values and objects in this folder and the PreSync Job in [`apps/db-setup`](../../../db-setup/kustomization.yaml). Built in Phase 3 [step 3.1](https://docs.russetleaf.dev/specs/phase-3/3.1-wordpress-aws-overlay/). No cluster syncs it yet: the root Application of `bootstrap/aws` comes from Phase 3 step 2.1.

## What is here

| Path | What it holds |
| --- | --- |
| `values.yaml` | The chart's values for aws.russetleaf.dev: the site's address, IAM to RDS Proxy, Valkey's token, the media bucket served through CloudFront, 3 replicas, the PodDisruptionBudget, the chart's HTTPRoute and network policy off; and, as comments, the chart extensions AWS needs |
| `ingress-public.yaml` | The ALB for the IngressGroup `rl-aws-wordpress`: HTTPS 443 only, the TLS policy, the web ACL `rl-aws-alb`, the load balancer attributes, CloudFront's prefix list, the `X-Origin-Verify` rule and the default `403` |
| `ingress-admin.yaml` | `/wp-admin` and `/wp-login.php` behind the ALB's Google sign-in, in the same group |
| `externalsecrets.yaml` | `wordpress-salts` (generated in the cluster), `wordpress-valkey-auth` and `wordpress-alb-oidc` (from Secrets Manager) |
| `hpa.yaml` | 3 to 10 pods on CPU |
| `networkpolicy.yaml` | The site's port from the VPC only, the metrics ports from Prometheus only, and egress to DNS, RDS Proxy, Valkey, S3, SES and the Pod Identity Agent |

No database password exists on AWS: WordPress signs in to RDS Proxy with IAM tokens, and the `db-setup` Job reads the master secret with its own Pod Identity role and connects straight to the instance.

## Pending

Each is marked `PENDING` in the files.

**The operator's decisions in the step 3.1 spec,** each built as its recommendation until answered:

- **Decision 1, ALB access logs (ELB.5), recommended A:** the logs need a bucket in `envs/aws-edge` that does not exist yet, so the attributes keep `access_logs.s3.enabled=false` until the answer and the bucket.
- **Decision 2, deletion protection (ELB.6), recommended A:** off (`deletion_protection.enabled=false`).
- **Decision 3, HTTPS to the pods (ELB.21, ELB.22), recommended A:** the backend protocol, health check, Service port `https` and the network policy's port 8443; the image and chart gain the TLS port first (chart extension 6).
- **Decision 4, the ALB sign-in's session, recommended A:** 4 hours (`auth-session-timeout: "14400"`).

**Pending decisions of earlier specs:** WordPress's node pool (step 1.4 decision 2, recommended C, `rl-use1-web`; node selection off until then); mail (step 1.7 decision 1, recommended A, the SES API; mail off until then); tracing (step 2.4 decision 1); the `wordpress-cloudwatch` `AnalysisTemplate` (step 0.2 decision 6, through step 2.4).

**Raised by this build, not yet in a spec:**

- **The `X-Origin-Verify` value:** the Load Balancer Controller takes a header condition's value only as text in the annotation, and the repository is public, so the value cannot be written in Git. The annotation holds a placeholder that never matches, so every request gets `403` until a way is settled (for example, a value written into the cluster at `demo-up` and set on the Ingress there).
- **Per-demo endpoints:** RDS Proxy's and Valkey's endpoints carry parts AWS assigns, and the media bucket's suffix is fixed when it is created; the values hold placeholders until it is settled how they reach the chart without being written by hand.
- **The ALB sign-in's redirect address:** CloudFront forwards every header but `Host`, so the ALB sees `origin.aws.russetleaf.dev` and builds its sign-in redirect on that name, while the spec adds `https://aws.russetleaf.dev/oauth2/idpresponse` to the Google client; the verifier checks which address the ALB uses before the client is changed.
- **`admin-ajax.php`:** it is under `/wp-admin`, so the ALB's sign-in also covers front-end requests to it from visitors; whether any plugin or theme on the site calls it for visitors is checked before the first demo.

**Chart extensions** (`russetleaf-wordpress`, through Phase 1's environments): IAM sign-in without the password Secret, S3 and SES through Pod Identity, placement by zone with the pool's toleration, Valkey over TLS, the TLS port, and the Rollout; `values.yaml` lists them.

**Other steps:** the chart's and image's digests (Phase 1 steps 5.1 and 5.3); the `apps` project's destination for `wordpress` (step 2.1, #95); Argo Rollouts on EKS (step 2.4); in `russetleaf-infra` (step 1.7), the Pod Identity association of `wordpress/db-setup` with `rl-aws-db-setup-secrets`, that role's `rds:DescribeDBInstances` on `rl-aws-wordpress`, and `wafv2:ListWebACLs` in `rl-aws-lb-controller-alb` for the web ACL by name; the redirect address in the Google client (a setup guide first).

## Checks

`tools/render_manifests.py` renders the Application into `rendered/aws/wordpress.yaml`, without the chart while it is pinned at the placeholder digest; CI checks it with kubeconform and Checkov. The chart was also rendered with `values.yaml` from the step 5.2 branch of `russetleaf-wordpress` (#40), which its schema accepts.
