# onprem-jobs: workflows for the private repository

Workflows that belong in the private repository `russetleaf-onprem-jobs`, whose workflows alone run on the self-hosted runners (Phase 1 [step 5.5](https://docs.russetleaf.dev/specs/phase-1/5.5-self-hosted-runners/)), kept here for review only until that repository's first content is prepared in its own clone ([improvement I1-73](https://docs.russetleaf.dev/phase-1-russetleaf-dev/improvements/)). Nothing here runs: GitHub reads workflows only from a repository's `.github/workflows/`.

| File | Its place in `russetleaf-onprem-jobs` | What it does |
| --- | --- | --- |
| `staging-test.yml` | `.github/workflows/staging-test.yml` | On-demand staging (step 5.6): brings up staging, scrubs it, tests it, deletes it and posts the result; dispatched with the inputs `version` and `digest` by `staging-promotion` (step 5.7) or by hand, and attaches the artifact `staging-results` with `summary.md` |

The workflow takes its steps from this repository's `main` (`scripts/staging-test/staging-test.sh` and the Job manifests in `apps/staging-data/` and `apps/smoke-tests/`), so a change to a step is reviewed here, with the manifests it runs.
