# WordPress on rl-use1

aws.russetleaf.dev, deployed by the Application `wordpress` ([`bootstrap/aws/wordpress.yaml`](../../../../bootstrap/aws/wordpress.yaml)) from the same `russetleaf-wordpress` chart and image as russetleaf.dev, with the values and objects in this folder and the PreSync Job in [`apps/db-setup`](../../../db-setup/kustomization.yaml). Built in Phase 3 [step 3.1](https://docs.russetleaf.dev/specs/phase-3/3.1-wordpress-aws-overlay/). No cluster syncs it yet: the root Application of `bootstrap/aws` comes from Phase 3 step 2.1.

## What is here

| Path | What it holds |
| --- | --- |
| `values.yaml` | The chart's values for aws.russetleaf.dev: the site's address, IAM to RDS Proxy, Valkey's token, the media bucket served through CloudFront, 3 replicas, the PodDisruptionBudget, the chart's HTTPRoute and network policy off; and, as comments, the chart extensions AWS needs |
| `ingress-public.yaml` | The ALB for the IngressGroup `rl-aws-wordpress`: HTTPS 443 only, the TLS policy, the web ACL `rl-aws-alb`, the load balancer attributes, CloudFront's prefix list, the `X-Origin-Verify` rule and the default `403` |
| `ingress-admin-ajax.yaml` | `/wp-admin/admin-ajax.php` alone, forwarded with no sign-in, matched first in the group (order 5) |
| `ingress-admin.yaml` | `/wp-admin` and `/wp-login.php` behind the ALB's Google sign-in, in the same group (order 10) |
| `externalsecrets.yaml` | `wordpress-salts` (generated in the cluster), `wordpress-valkey-auth` and `wordpress-alb-oidc` (from Secrets Manager) |
| `hpa.yaml` | 3 to 10 pods on CPU |
| `networkpolicy.yaml` | The site's port from the VPC only, the metrics ports from Prometheus only, and egress to DNS, RDS Proxy, Valkey, S3, SES and the Pod Identity Agent |

No database password exists on AWS: WordPress signs in to RDS Proxy with IAM tokens, and the `db-setup` Job reads the master secret with its own Pod Identity role and connects straight to the instance.

## What the ALB's sign-in needs from the edge

The Ingresses match the host `aws.russetleaf.dev`, the name visitors use, and the ALB's Google sign-in builds its redirect on it, so the edge and the Google client must agree:

- **CloudFront forwards everything:** the always-on distribution's default behavior (Phase 3 step 1.2) forwards all viewer headers, including the viewer's `Host`, all cookies and all query strings, and uses HTTPS on 443 end to end, from the viewer to CloudFront and from CloudFront to the ALB. AWS's "[Prepare to use Amazon CloudFront](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/listener-authenticate-users.html#cloudfront-requirements)" lists "Forward request headers (all)", "Query string forwarding and caching (all) — Ensures that the load balancer has access to the query string parameters required to authenticate the user with the IdP.", "Cookie forwarding (all) — Ensures that CloudFront forwards all authentication cookies to the load balancer." and "ensure that HTTPS port 443 is consistently used throughout the entire connection path. Otherwise, authentication failures can occur because the client OIDC redirect URLs do not match the port number of the originally generated URI." The task is in the step 1.2 spec, which changes the default behavior's origin request policy from `AllViewerExceptHostHeader`, as [ADR 3009](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/adr/3009-edge-waf-on-cloudfront-free-plan/) names it, to one that forwards `Host`, pending the operator's confirmation of that change to the ADR.
- **The ALB's certificate covers aws.russetleaf.dev:** with `Host` forwarded, CloudFront requires that the origin's certificate "include a domain name that matches either the **Origin Domain** that you specified for the CloudFront distribution or the `Host` header of the origin request" ([HTTP 502 status code](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/http-502-bad-gateway.html#ssl-negotitation-failure)); the controller finds step 1.2's ACM certificate for `aws.russetleaf.dev` from the Ingresses' `tls` host. CloudFront still connects to `origin.aws.russetleaf.dev`, the record ExternalDNS writes from the public Ingress's `hostname` annotation alone (`ingress-hostname-source: annotation-only`, under its `--domain-filter`), so it never writes a record for `aws.russetleaf.dev`.
- **One redirect URL:** only `https://aws.russetleaf.dev/oauth2/idpresponse` is registered in aws.russetleaf.dev's Google OAuth client. AWS asks to "Allow one of the following redirect URLs in your IdP app, whichever your users will use, where DNS is the domain name of your load balancer and CNAME is the DNS alias for your application: https://DNS/oauth2/idpresponse, https://CNAME/oauth2/idpresponse" ([Authenticate users using an Application Load Balancer](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/listener-authenticate-users.html#oidc-requirements)); visitors use the alias, and neither the ALB's own name nor the origin's is registered, since only CloudFront can reach the ALB.
- **`admin-ajax.php` is not behind the sign-in:** the WordPress handbook's "[AJAX](https://developer.wordpress.org/plugins/javascript/ajax/)" says "All WordPress AJAX requests must be sent to `wp-admin/admin-ajax.php`." and, for front-end pages, "For a page from the public area, you will need to establish the correct URL yourself.", so visitors' requests reach that address too. `ingress-admin-ajax.yaml` forwards `/wp-admin/admin-ajax.php` with no authenticate action, at group order 5, ahead of the admin Ingress's `/wp-admin` rule at 10. Its path condition is exact: AWS's "[Condition types for listener rules](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/rule-condition-types.html#path-conditions)" says "The path pattern is applied only to the path of the URL, not to its query parameters." and "A path pattern is case-sensitive", so the rule matches the AJAX address with any query string and no other `/wp-admin` path; and the listener "evaluates the request against each rule in priority order, starting with the lowest numbered rule" ([Listener rules](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/listener-rules.html)).

**First sign-in check,** in the first demo session, before WordPress's own sign-in is tried: open `https://aws.russetleaf.dev/wp-admin/` in a private browser window and, on Google's sign-in page, read the address bar: its `redirect_uri` parameter reads `https%3A%2F%2Faws.russetleaf.dev%2Foauth2%2Fidpresponse` (that is, `https://aws.russetleaf.dev/oauth2/idpresponse`). A `redirect_uri` naming `origin.aws.russetleaf.dev` or the ALB's `elb.amazonaws.com` name means CloudFront is not forwarding `Host`, and Google answers `redirect_uri_mismatch`; the edge's origin request policy is fixed before anything else. Then `curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' https://aws.russetleaf.dev/wp-admin/admin-ajax.php` prints WordPress's own answer to a request with no action (`400` and no redirect URL), not a `302` to `accounts.google.com`, which shows the AJAX rule is matched first.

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
- **The edge's `Host` forwarding:** the change of the default behavior's origin request policy that "What the ALB's sign-in needs from the edge" describes, pending the operator because [ADR 3009](https://docs.russetleaf.dev/phase-3-aws-russetleaf-dev/adr/3009-edge-waf-on-cloudfront-free-plan/) names `AllViewerExceptHostHeader`.

**Chart extensions** (`russetleaf-wordpress`, through Phase 1's environments): IAM sign-in without the password Secret, S3 and SES through Pod Identity, placement by zone with the pool's toleration, Valkey over TLS, the TLS port, and the Rollout; `values.yaml` lists them.

**Other steps:** the chart's and image's digests (Phase 1 steps 5.1 and 5.3); the `apps` project's destination for `wordpress` (step 2.1, #95); Argo Rollouts on EKS (step 2.4); in `russetleaf-infra` (step 1.7), the Pod Identity association of `wordpress/db-setup` with `rl-aws-db-setup-secrets`, that role's `rds:DescribeDBInstances` on `rl-aws-wordpress`, and `wafv2:ListWebACLs` in `rl-aws-lb-controller-alb` for the web ACL by name; the redirect address in the Google client (a setup guide first).

## Checks

`tools/render_manifests.py` renders the Application into `rendered/aws/wordpress.yaml`, without the chart while it is pinned at the placeholder digest; CI checks it with kubeconform and Checkov. The chart was also rendered with `values.yaml` from the step 5.2 branch of `russetleaf-wordpress` (#40), which its schema accepts.
