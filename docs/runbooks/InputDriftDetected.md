# Runbook: InputDriftDetected

- **Alert:** `InputDriftDetected`
- **Severity:** info (pending the operator: as written, the chart's `InfoInhibitor` silences an info alert that fires without a warning or critical alert beside it, so the severity may change before the step is built)
- **Components:** the daily online evaluation (`CronWorkflow` `online-eval-daily` in `online-eval`), its Evidently drift report, the evaluation set (the drift reference) and the posts published on the site
- **Related decisions:** [ADR 2001](https://docs.russetleaf.dev/phase-2-ai-mlops/adr/2001-mlops-lifecycle/), [ADR 2005](https://docs.russetleaf.dev/phase-2-ai-mlops/adr/2005-fine-tuning-on-a-rented-gpu/)

> [!NOTE]
> A draft, written before Phase 2 step 4.6 is built: the alert follows the rule in `platform/argo-workflows/base/rules/online-eval.yaml`, and the checks follow the [step 4.6 spec](https://docs.russetleaf.dev/specs/phase-2/4.6-online-evaluation-and-drift/). They are checked against the built workflow before the runbook is rehearsed (the step's acceptance test: a batch of unusually long or off-topic posts replayed in staging).

## Summary

Evidently found dataset drift, at least half of the descriptor columns drifting (its default), between the day's posts and the evaluation set, on each of the last 3 daily runs. The rule reads this as two conditions over a 50-hour window, which holds the last 3 runs' values:

- **The drift share:** its lowest value in the window is at or over 0.5, so all three runs drifted.
- **Two new runs:** the last-success timestamp changed at least twice in the window, so the window holds at least two new runs besides the one before them, and a new series does not alert on its first runs.

The descriptors are the post's length in characters and words, its share of out-of-vocabulary words, and its topic (WordPress categories). A fourth, the post's detected language, is in the spec but not yet built: it is deferred until the operator picks a language detector, so the report has no language column and a post in another language shows mainly as a raised share of out-of-vocabulary words. The posts the summarizer now sees differ from the ones its prompt and the gate were tested on, so the evaluation set may no longer represent production. The `for:` period (5 minutes) is a placeholder until the first month's figures set it.

## Symptoms

`InputDriftDetected` in `#rl-mlops`, with the lowest drift share of the three runs. On the `Online evaluation` dashboard in Grafana, the drift share at or over 0.5 for three days, and one or more descriptors' drift scores raised.

## Impact

No direct impact: **SEV3** at most (in [`incident-response.md`](incident-response.md)), and usually no incident. It is a signal to check the evaluation set and the summaries; if quality falls with it, `SummaryQualityDegraded` fires as well.

## Checks

The checks read MLflow and Grafana only; no cluster command is needed, so the WireGuard and `kubectl` context check of the [template](TEMPLATE.md) does not apply.

1. **Which descriptors drifted:** in MLflow, the experiment `post-summarizer-online-evaluation`, the last 3 daily runs; open each run's drift report (the HTML artifact).

    **Expected:** the report lists each descriptor with its drift score and whether it drifted. Length or word count alone points to longer or shorter posts; topic to new categories; out-of-vocabulary words to new terms, posts in another language (until the deferred language descriptor is built) or a broken text extraction.

2. **The runs behind the alert:** in the same experiment, the dates of the last 3 runs.

    **Expected:** three runs on three consecutive days. A day without a run means the window spans fewer daily runs than it seems; if runs are missing, [`OnlineEvalStale.md`](OnlineEvalStale.md) applies as well.

3. **The sample behind the report:** in the same runs' parameters, the number of posts compared.

    **Expected:** at least 20 posts, or, on a quiet day, the last 7 days' posts, as the spec sets. A run that fell back to 7 days on several days in a row compares mostly the same posts, so three drifted runs may be one unusual week.

4. **The posts themselves:** on the site, the posts published in the window.

    **Expected:** a reason the operator recognizes (a series of long posts, a new category, a guest post in another language, which the report shows only through the share of out-of-vocabulary words while the language descriptor is deferred). Posts that look broken (markup in the text, empty bodies) point to the WordPress side or the workflow's text extraction rather than real drift.

5. **Quality alongside:** on the dashboard, the pass ratio and judge score for the same days.

    **Expected:** steady quality means the summarizer handles the new posts; falling quality means the drift matters, and `SummaryQualityDegraded.md` applies.

## Likely causes

1. A real change in what the site publishes (new topics, longer posts, another language).
2. A batch of unusual posts (an import, a series), which ends on its own.
3. A fault in the workflow's input (broken text extraction, categories missing from the WordPress route), which looks like drift.
4. An evaluation set that no longer matches the site, after months of gradual change.

## Fixes

- **A real, lasting change** (no immediate change; a proposal): add representative posts to the evaluation set (step 4.1's process, through the evaluation gate), and let step 4.10's retraining check propose a prompt or model change if quality falls. A change to the evaluation set is a new dataset version, logged in MLflow, and moves the drift reference.

    **Expected:** after the new dataset version, the next runs' drift share below 0.5, and the alert resolves.

- **A batch of unusual posts** (none): note it in `#rl-mlops`; the alert resolves once the window holds a run without drift.

    **Expected:** the drift share below 0.5 within a few runs.

- **A fault in the input** (risk low, reversible, Git): fix the extraction or the route in its own repository (`russetleaf-llm-summarizer`'s `online-eval/`, or the WordPress plugin), with a test.

    **Expected:** the next run's report shows the descriptors back in range.

## Escalation

None on its own. If quality falls as well, follow `SummaryQualityDegraded.md`; a change to the evaluation set or the thresholds is brought to the operator.

## Related

The `Online evaluation` dashboard in Grafana; the MLflow experiment `post-summarizer-online-evaluation`; `SummaryQualityDegraded.md` and [`OnlineEvalStale.md`](OnlineEvalStale.md); Evidently's [data drift preset](https://docs.evidentlyai.com/metrics/preset_data_drift); the [Phase 2 step 4.6 spec](https://docs.russetleaf.dev/specs/phase-2/4.6-online-evaluation-and-drift/).
