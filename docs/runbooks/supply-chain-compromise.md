# Runbook: supply-chain compromise

- **Alert:** none: a situation (a compromised workflow, runner, dependency or signing identity), found by a GitHub security advisory, a Renovate or dependency-review finding, an unexpected signed image, or a report
- **Severity:** SEV1
- **Components:** the GitHub Actions workflows that build, sign and promote images (`russetleaf-wordpress`, `russetleaf-gitops`), the self-hosted runners (Actions Runner Controller, scale sets `rl-onprem` and `rl-onprem-staging`), the GitHub Apps, Kyverno's image verification
- **Related decisions:** [ADR 1013](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1013-image-supply-chain/) (signed images and attestations), [ADR 1046](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1046-incident-response-and-runbook-index/) (order of work, emergency changes), [ADR 1063](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1063-change-management/) (change paths)

> [!WARNING]
> **Draft until rehearsed.** Written on 2026-12-29 in Phase 1 [step 7.14](https://docs.russetleaf.dev/specs/phase-1/7.14-incident-runbooks/), before the image pipeline (step 5.1), promotion (steps 5.3 and 5.7), the runners (step 5.5) and Kyverno (step 6.1) are merged; the names below come from those steps' branches and are confirmed when each merges. The verifier checks its commands before it is followed; the step 7.14 Kyverno drill and the supply-chain tabletop rehearse it.

## Summary

Something that builds or vouches for the project's images may be in an attacker's hands: a workflow file, a third-party action or dependency, a self-hosted runner, a GitHub App's key, or the keyless signing identity (the workflow and ref that Kyverno trusts). The response stops promotion first, finds every image digest the compromise could have produced, narrows what Kyverno admits, revokes the pipeline's credentials and rebuilds the runners, and rebuilds and re-signs the images from a known-good commit.

## Symptoms

- A GitHub security advisory or a Renovate or dependency-review finding for an action or dependency the workflows use, saying it was compromised (malicious code in a release).
- A workflow run nobody started, a change to a workflow file nobody reviewed, or a run on a self-hosted runner from an unexpected repository.
- An image in GHCR, or running in the cluster, whose signature or attestation names an unexpected workflow, ref or commit.

## Impact

An attacker who controls the build can ship code that the cluster admits as trusted, and can read every secret the pipeline can read. Declare **SEV1** ([`incident-response.md`](incident-response.md)). The site keeps running on the digests already deployed while this runbook works; nothing new is promoted until it ends.

## Checks

Commands run from the workstation, with the GitHub CLI signed in as the operator (`gh auth status` shows the account and `github.com`) and, for the cluster, the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig (`kubectl config current-context` prints `rl-onprem`). This section changes nothing. Post each command and its result in the incident thread.

**1. The workflows and their recent runs:**

```bash
gh workflow list --repo russetleaf/russetleaf-wordpress --all
gh workflow list --repo russetleaf/russetleaf-gitops --all
gh run list --repo russetleaf/russetleaf-wordpress --limit 30 --json databaseId,workflowName,headBranch,headSha,event,createdAt --jq '.[] | [.createdAt, .workflowName, .headBranch, .headSha[0:7], .event] | @tsv'
gh api 'repos/russetleaf/russetleaf-wordpress/actions/runs?per_page=30' --jq '.workflow_runs[] | [.created_at, .name, .actor.login, .triggering_actor.login] | @tsv'
```

Expected: the workflows with their state (`active`); the last 30 runs, then the same runs with the user who started each (`gh run list` has no field for the user, so the REST API gives it). A run from an unexpected branch, event or user, or of a workflow file changed without a reviewed pull request, marks where the compromise entered. Record the first suspect run's time and commit.

**2. The digests running in the cluster:**

```bash
kubectl get pods -A -o jsonpath='{range .items[*]}{.metadata.namespace}{"\t"}{range .status.containerStatuses[*]}{.imageID}{" "}{end}{"\n"}{end}' \
  | grep 'ghcr.io/russetleaf/' | sort -u
```

Expected: one line per namespace with each project image's `@sha256:` digest.

**3. Who built each digest.** For each project digest from check 2 and each one GHCR holds from after the time in check 1 (**Packages** on the repository's GitHub page lists them):

```bash
gh attestation verify oci://ghcr.io/russetleaf/<image>@sha256:<digest> --owner russetleaf --format json \
  | jq -r '.[].verificationResult.signature.certificate | [.buildSignerURI, .sourceRepositoryRef, .sourceRepositoryDigest] | @tsv'
```

Expected: the signer is the workflow Kyverno trusts (for `russetleaf-wordpress`, `https://github.com/russetleaf/russetleaf-wordpress/.github/workflows/build.yml@refs/heads/main`), on `refs/heads/main`, from a commit before the compromise. A digest signed by another workflow or ref, or built from a commit at or after the time in check 1, is **affected**: list it in the thread. A digest whose verification fails is affected too.

**4. What an affected image contains,** from its SBOM, for a compromised dependency:

```bash
gh attestation verify oci://ghcr.io/russetleaf/<image>@sha256:<digest> --owner russetleaf \
  --predicate-type https://spdx.dev/Document/v2.3 --format json \
  | jq -r '.[].verificationResult.statement.predicate.packages[] | [.name, .versionInfo] | @tsv' | grep -i '<package>'
```

Expected: the compromised package and its version when the image contains it, nothing when it does not. The predicate type is the one step 5.1's workflow attests with; it is confirmed at the drill.

## Likely causes

- A third-party action or dependency released with malicious code (a tag moved, a maintainer's account taken over); the workflows pin actions by commit, so this needs a Renovate update merged with it.
- A workflow file changed through a pull request whose review missed it.
- A self-hosted runner reused or tampered with (the scale sets run ephemeral runners, so this would mean the runner image or the controller).
- A GitHub App's private key leaked (`russetleaf-runners`, `russetleaf-dispatch`, `russetleaf-promotion`, `russetleaf-renovate`).

## Fixes

Work in this order, and post in the thread when each stage ends.

**1. Stop promotion** (risk low, reversible, command). Disable the workflows that release, rebuild and promote images, and the one that is affected, so that nothing new is built or promoted:

```bash
gh workflow disable release.yml --repo russetleaf/russetleaf-wordpress
gh workflow disable rebuild.yml --repo russetleaf/russetleaf-wordpress
gh workflow disable secret-rotation-image.yml --repo russetleaf/russetleaf-gitops
gh workflow disable <affected workflow file> --repo russetleaf/<repo>
gh workflow list --repo russetleaf/russetleaf-wordpress --all
```

Expected: `✓ Disabled <workflow name>` for each, then each listed as `disabled_manually`. The promotion workflow of step 5.7 is disabled the same way once it exists (its file name is confirmed when step 5.7 merges). `build.yml` is a reusable workflow called by the others, so disabling its callers stops it. Close any open promotion pull requests (`promote/<image>-<version>` branches) without merging.

**2. Narrow what Kyverno admits** (risk medium, reversible, Git change; an emergency change only if GitHub or Argo CD is the thing compromised). The policy for each image, `platform/kyverno-policies/base/project/images-<image>.yaml` (`ImageValidatingPolicy`, attestor `build`), names one `subject`, the workflow and ref trusted to sign:

```yaml
identities:
  - issuer: https://token.actions.githubusercontent.com
    subject: https://github.com/russetleaf/russetleaf-wordpress/.github/workflows/build.yml@refs/heads/main
```

- **The trusted workflow is not the compromised one** (another workflow or ref signed images): the policy already rejects its images; confirm with check 3 that every running digest has the trusted signer, and go on.
- **The trusted workflow itself was compromised from a commit on:** pin the Deployment to the last known-good digest from check 3 by a pull request, and, until the rebuild in step 5, change the policy to admit only the known-good digests (a `matchImageReferences` entry per digest in place of the glob), in the same pull request. Confirm that the policy's `validationActions` is `Deny`; step 6.1 starts it in `Audit`, which only reports.
- **GitHub or Argo CD's source is in doubt:** make the same change with [`emergency-change.md`](emergency-change.md) on the Application `kyverno-policies`, and reconcile it within 24 hours.

Check that a pod with an affected digest would be refused:

```bash
kubectl -n wordpress-staging run supply-chain-test --image=ghcr.io/russetleaf/<image>@sha256:<affected digest> --restart=Never --dry-run=server
```

Expected: refused by the admission webhook, naming `images-<image>`. A `created (server dry run)` means the policy still admits it: stop and fix the policy before going on.

**3. Revoke the pipeline's credentials and rebuild the runners** (risk medium, command). For each GitHub App the compromise could reach, generate a new private key, delete the old one and replace it where it is stored, by the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/)'s rows: the self-hosted runners' GitHub App key (Secrets Manager `rl/onprem/actions-runner-controller-runners/github-app`, synced into the Secret `actions-runner-controller-github-app`), the OpenTofu GitHub apps' private keys, and the Renovate app private key. Then remove every runner registration and let the scale sets register new ephemeral runners with the new key:

```bash
gh api /orgs/russetleaf/actions/runners --jq '.runners[] | [.id, .name, .status] | @tsv'
```

Expected: the runners registered now, with their IDs. For each, `gh api -X DELETE /orgs/russetleaf/actions/runners/<id>` (expected: no output). Then:

```bash
kubectl -n actions-runner-controller-runners annotate externalsecret actions-runner-controller-github-app force-sync="$(date +%s)" --overwrite
kubectl -n actions-runner-controller-runners delete pods --all
kubectl -n actions-runner-controller-runners get pods
```

Expected: the `ExternalSecret` `annotated`; the old runner pods `deleted`; new listener pods `Running` within a few minutes, which shows the new key works. The namespace and Secret names are those of step 5.5's branch, confirmed when it merges.

**4. Rebuild and re-sign from a known-good commit** (risk medium, reversible, Git change). In the affected repository, revert or fix the change that let the compromise in (the workflow file, the pinned action or dependency) by a reviewed pull request; then turn the workflows back on and release from the fixed `main`:

```bash
gh workflow enable release.yml --repo russetleaf/russetleaf-wordpress
gh workflow enable rebuild.yml --repo russetleaf/russetleaf-wordpress
gh workflow enable secret-rotation-image.yml --repo russetleaf/russetleaf-gitops
```

Expected: `✓ Enabled <workflow name>` for each. The new release runs the normal path: build, scan, sign and attest, staging, then promotion ([ADR 1063](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1063-change-management/)). Check the new digest with check 3 (the trusted signer, a commit after the fix), return the Kyverno policy to its glob by a pull request once every running digest is a rebuilt one, and delete the affected versions from GHCR (**Packages**, the version, **Delete version**) once the postmortem no longer needs them.

**5. Hand off:**

- Every secret the pipeline could read (the Actions secrets of the affected repositories, the cloud roles its OIDC tokens could assume, the keys above): the [credential leak runbook](https://docs.russetleaf.dev/runbooks/credential-leak/), checking each for use since the time in check 1.
- An affected image that ran in the cluster: treat its pods as compromised, with the forensics runbook (`compromised-container.md`, step 7.13; **Pending**), and [`cluster-compromise.md`](cluster-compromise.md) if the image had cluster-wide rights.
- The postmortem, within a week.

## Escalation

- A compromised third-party action or package: report it to its maintainers and to GitHub (the advisory database), and check whether GitHub has already published an advisory.
- A compromise of GitHub itself, or of the organization's owner account: the break-glass kit compromise runbook and GitHub support.

## Related

- [`incident-response.md`](incident-response.md), [`emergency-change.md`](emergency-change.md).
- GitHub CLI: [`gh workflow disable`](https://cli.github.com/manual/gh_workflow_disable), [`gh workflow enable`](https://cli.github.com/manual/gh_workflow_enable), [`gh attestation verify`](https://cli.github.com/manual/gh_attestation_verify). GitHub REST API: [self-hosted runners](https://docs.github.com/en/rest/actions/self-hosted-runners). Kyverno: [Sigstore image verification](https://release-1-18-0.kyverno.io/docs/policy-types/cluster-policy/verify-images/sigstore/) (the versioned page for v1.20 is checked when step 6.1 pins it).
- The [runbook index](https://docs.russetleaf.dev/runbooks/).
