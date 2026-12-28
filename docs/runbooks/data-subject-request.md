# Runbook: a data-subject request

- **Alert:** none (a runbook for a situation, not an alert)
- **Severity:** none: a request, not an incident, unless it shows a breach
- **Components:** WordPress (WP-CLI's personal-data tools), the media bucket, the `privacy@russetleaf.dev` group
- **Related decisions:** [ADR 1036](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1036-compliance-frameworks-and-privacy/)

> [!IMPORTANT]
> Drafted on 2026-12-28, before the step 5.12 build. Its commands were checked by the verifier on 2026-12-28; it is not yet rehearsed. Four parts it relies on are not built or not yet confirmed:
>
> - the erasure log and its commands (step 5.12 decision 4);
> - the place where exports are written (step 5.2 decision 8, pending): until it is set, WordPress refuses every export with "Personal-data exports are off: …";
> - whether WordPress's zip file can be written through S3-Uploads' stream wrapper at all: no WordPress, S3-Uploads or PHP page says so, so one end-to-end `wp user privacy-request export` against the Compose stack (Moto) runs before this runbook is first used;
> - the privacy address's **Send mail as** setting ([Google Workspace setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/google-workspace/#part-8-replies-from-the-privacy-address)).

## Summary

Someone asks, usually by email to `privacy@russetleaf.dev`, for a copy of the personal data RussetLeaf holds about them (access), for it to be erased, corrected or no longer used, or for a copy they can take elsewhere. The operator confirms who is asking, finds the data with the [record of processing](https://docs.russetleaf.dev/privacy/record-of-processing/), and answers within **one month** of receiving the request, a time that can be extended by two further months for a complex request, provided the person is told within the first month (GDPR Article 12(3)). The answer comes from `privacy@russetleaf.dev`, never from a personal address.

The data that matters is in the WordPress database: comments (name, email address, URL, IP address, user agent, text) and, for admins, user accounts. WordPress's own personal-data tools export and erase it, run through WP-CLI. WordPress's admin screens for the same tools are not used: their confirmation link points at `/wp-login.php`, behind Cloudflare Access, which a visitor cannot pass, and their download links point at `media.russetleaf.dev`, which refuses the export files.

What cannot be erased at once is said in every answer: locked backups keep the data until they expire (up to 12 months for the monthly copies), and the erasure is re-applied after any restore from them ([After a restore](#after-a-restore)); logs and alerts expire on their own schedule.

## Symptoms

- An email to `privacy@russetleaf.dev` (the Gmail label `privacy`), or to `security@russetleaf.dev` or the operator, asking for access, erasure, correction, restriction, objection or a portable copy.
- A request in a comment: it is not published; the operator replies by email to the comment's address.

## Impact

| Request | Deadline | What the person gets |
|---|---|---|
| Access, or a portable copy | One month (extendable by two, with notice in the first month) | The zip WordPress builds of everything it holds about the address, and a list of where else their data may be (logs, backups) with the retention of each, from the record of processing |
| Erasure | One month | Their comments anonymized (author "Anonymous"; email address, URL and user agent emptied; IP address truncated; the comment's text kept, unless they ask for the comment itself to go); the statement that locked backups expire on their own and the erasure is re-applied after any restore |
| Correction | One month | The corrected comment or account details |
| Objection or restriction | One month | Their comments unpublished, or erased, as they ask |

A request is free of charge. One that is manifestly unfounded or excessive may be refused; the reply then gives the reason, the possibility of complaining to a supervisory authority and the possibility of seeking a judicial remedy (GDPR Article 12(4)).

## Checks

Do these before anything is exported or erased.

1. **Record the request:** apply the Gmail label `privacy` to the message, and note the date it arrived; the deadline runs from that date.
2. **Confirm who is asking.** Reply from `privacy@russetleaf.dev` to the address the data is held under, asking the person to confirm the request by replying from it. A confirmed reply from that address is enough for comments, which hold nothing but what the person typed; ask for nothing more than is needed. A request for an address other than the sender's waits until that address confirms.
3. **Find the data.** In the operator's own terminal, with the WireGuard tunnel up (`nmcli connection up rl-onprem-vpn`) and the operator's kubeconfig, enter the address (the prompt waits for it; nothing is shown on a command line):

    ```bash
    read -r -p "Requester's email address: " RL_EMAIL
    ```

    Then check WP-CLI's version and list what WordPress holds under the address:

    ```bash
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp cli version
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- \
      wp comment list --author_email="${RL_EMAIL}" --fields=comment_ID,comment_date,comment_approved,comment_post_ID
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- \
      wp user list --search="${RL_EMAIL}" --search_columns=user_email --fields=ID,user_login,user_email
    ```

    **Expected:** `WP-CLI 3.0.1` or later (the `privacy-request` commands are available since WP-CLI 3.0.0); a table of the person's comments, if any; and an empty user list for a visitor (a user is listed only for an admin). Nothing found means WordPress holds no data under that address; the answer says so, with the logs' and backups' retention.

## Likely causes

- **A visitor who commented** wants a copy of what is held, or the comment and their details removed.
- **Someone checking** what the site keeps about them, often after reading the privacy notice.
- **A breach notice** from the project, which prompts the people told to ask what was held ([personal data breach runbook](https://docs.russetleaf.dev/runbooks/personal-data-breach/)).
- **A mistaken or fraudulent request:** an address the project does not hold, or someone asking about another person's address, which [Checks](#checks) step 2 catches.

## Fixes

### Access, or a portable copy

1. **Export.** In the same terminal, with `RL_EMAIL` set, create a confirmed request and run WordPress's exporters for it. WP-CLI's `export` "Runs all registered data exporters for the email address associated with the request, generates a ZIP file containing the data, then marks the request as completed.", and prints the zip's path:

    ```bash
    RL_REQUEST_ID="$(kubectl -n wordpress exec deploy/wordpress -c wordpress -- \
      wp user privacy-request create "${RL_EMAIL}" export_personal_data --status=confirmed --porcelain)"
    RL_EXPORT_PATH="$(kubectl -n wordpress exec deploy/wordpress -c wordpress -- \
      wp user privacy-request export "${RL_REQUEST_ID}" 2>&1 | sed -n 's/^Success: Exported personal data to: //p')"
    echo "Request ${RL_REQUEST_ID}: ${RL_EXPORT_PATH}"
    ```

    **Expected:** `Request <number>: s3://<media-bucket>/wp-personal-data-exports/wp-personal-data-file-<…>.zip` under step 5.2 decision 8's option A, or `…/uploads/wp-personal-data-exports/…` under option B. The file name follows WordPress core (`wp-personal-data-file-` and a random 32-character string); WP-CLI's own example shows a different name, so the screen is the check. `Personal-data exports are off: …` means decision 8 is not yet set. An empty path means the export failed: run the `export` line again without the `sed`, with the same `RL_REQUEST_ID`, to see its message. Do not run the `create` line again: WordPress refuses a second request for the same address while the first is incomplete ("An incomplete personal data request for this email address already exists."), so `RL_REQUEST_ID` would come back empty; to start over, delete the first request with `wp user privacy-request delete "${RL_REQUEST_ID}"`.

2. **Download it to memory, not to disk,** signed in to AWS as `rl-onprem-admin`, the account `russetleaf-onprem` (which owns the media bucket) with the `admin` permission set, whose rights include `s3:GetObject`, `s3:ListBucketVersions` and `s3:DeleteObjectVersion` on the bucket. If `aws sts get-caller-identity --profile rl-onprem-admin` fails, `aws sso login --sso-session russetleaf` opens the AWS access portal, `https://russetleaf.awsapps.com/start`, which asks, in the order it shows them, for the IAM Identity Center user's name and its password, both in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a touch of a YubiKey, its MFA device, and then, if it appears, an approval screen on which the client name begins with `botocore-client-`. AWS's documentation does not name that screen's approval button; it is the button that allows the access request on the screen showing that name. Then:

    ```bash
    aws s3 cp "${RL_EXPORT_PATH}" "/dev/shm/rl-privacy-export-${RL_REQUEST_ID}.zip" --profile rl-onprem-admin
    ls -l "/dev/shm/rl-privacy-export-${RL_REQUEST_ID}.zip"
    ```

    **Expected:** the zip is listed, with a size above zero.

3. **Send it** from Gmail, as `privacy@russetleaf.dev` (the **From** line), attaching `/dev/shm/rl-privacy-export-<request-id>.zip`, with the list of the other places their data may be and the retention of each, from the record of processing.
4. **Delete every copy:** the local file, then every version of the object in the bucket, since the media bucket is versioned and a plain delete would leave the zip as a noncurrent version for 90 days:

    ```bash
    rm -f "/dev/shm/rl-privacy-export-${RL_REQUEST_ID}.zip"
    RL_BUCKET="$(printf '%s' "${RL_EXPORT_PATH#s3://}" | cut -d/ -f1)"
    RL_KEY="${RL_EXPORT_PATH#s3://"${RL_BUCKET}"/}"
    aws s3api list-object-versions --bucket "${RL_BUCKET}" --prefix "${RL_KEY}" --profile rl-onprem-admin --output json \
      | jq -r --arg k "${RL_KEY}" '((.Versions // []) + (.DeleteMarkers // []))[] | select(.Key == $k) | .VersionId' \
      | while read -r RL_VERSION; do
        aws s3api delete-object --bucket "${RL_BUCKET}" --key "${RL_KEY}" --version-id "${RL_VERSION}" --profile rl-onprem-admin --no-cli-pager
      done
    aws s3api list-object-versions --bucket "${RL_BUCKET}" --prefix "${RL_KEY}" --profile rl-onprem-admin --output json \
      | jq '((.Versions // []) + (.DeleteMarkers // [])) | length'
    ```

    **Expected:** one `{"VersionId": …}` response per version deleted, then `0`. Whether the daily copies of the media bucket (the Backup account's replicas and the R2 copy, step 2.5) also took the zip depends on the prefix those copies cover; until step 2.5 settles it, the answer to the person does not say the zip is gone from every copy.

### Erasure

1. **Erase.** In the same terminal, with `RL_EMAIL` set. WP-CLI's `erase` "Runs all registered data erasers for the email address associated with the request, then marks the request as completed.":

    ```bash
    RL_REQUEST_ID="$(kubectl -n wordpress exec deploy/wordpress -c wordpress -- \
      wp user privacy-request create "${RL_EMAIL}" remove_personal_data --status=confirmed --porcelain)"
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp user privacy-request erase "${RL_REQUEST_ID}"
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- \
      wp comment list --author_email="${RL_EMAIL}" --format=count
    ```

    **Expected:** a success message from `erase`, then `0`: no comment is left under the address. The comments themselves remain, shown as by "Anonymous"; if the person asked for the comments to go, delete each one found in [Checks](#checks) with `wp comment delete <comment-id> --force`. If `RL_REQUEST_ID` comes back empty, an earlier request for the address is still incomplete: rerun only the `erase` line with that request's ID, or delete it first, as in the export above.

2. **Record the erasure in the erasure log,** with the erasure log's command (step 5.12 decision 4: a keyed hash of the address in `rl/onprem/wordpress/erasure-log`, never the address itself). The command and its expected output are added here when the erasure log is built.
3. **Clear the rest that can be cleared:** delete any Slack message that quotes the address; logs in Loki, Cloudflare and Tempo expire within their retention (7 or 90 days, 31 days, 3 days) and are not edited.
4. **Answer** from `privacy@russetleaf.dev`: what was erased, what remains until it expires (the locked backups, up to 12 months, and the logs), and that the erasure is re-applied after any restore.

### Correction, objection or restriction

- **Correction:** `wp comment update <comment-id> --comment_author=<name>` (or `--comment_author_url=`, `--comment_content=`), in the same way as the commands above.
- **Objection or restriction:** `wp comment unapprove <comment-id>` takes a comment off the site and keeps it; erasure, above, removes the person's details.

### After a restore

Every restore of the WordPress database (`rollback-data.md` in this folder, when it is written; bootstrap step 8 of the [disaster recovery plan](https://docs.russetleaf.dev/phase-1-russetleaf-dev/disaster-recovery/); step 5.6's staging scrub) can bring back data that was erased. Before the restored site serves visitors, the erasure log's re-apply command runs every logged erasure again against the restored database. The command and its expected output are added here when the erasure log is built.

### Closing the request

Record in the request's Gmail thread the date of the answer and what was done; the thread is the record that the request was answered. How long the request and its correspondence are kept is not yet set (an open question in the [record of processing](https://docs.russetleaf.dev/privacy/record-of-processing/#processing)). Clear the terminal's variables with `unset RL_EMAIL RL_REQUEST_ID RL_EXPORT_PATH RL_BUCKET RL_KEY`.

## Escalation

- **The deadline cannot be met:** tell the person within the first month that the answer is extended, by how long (two months at most) and why.
- **The request is about something this runbook does not cover** (data a processor holds, such as Cloudflare's or Slack's records): answer what the project holds, and point the person to the processor named in the record of processing.
- **The request shows a breach** (data where it should not be, an address the project never collected): follow the [personal data breach runbook](https://docs.russetleaf.dev/runbooks/personal-data-breach/), through [`incident-response.md`](incident-response.md).
- **A complaint:** the person may complain to a supervisory authority; the reply says so, and the operator answers the authority's questions with this runbook's record.

## Related

- [Record of processing](https://docs.russetleaf.dev/privacy/record-of-processing/): every kind of personal data, where it is and its retention.
- [Personal data breach runbook](https://docs.russetleaf.dev/runbooks/personal-data-breach/).
- [Compliance scope](https://docs.russetleaf.dev/security/compliance/).

## References

- WordPress: ["wp user privacy-request export"](https://developer.wordpress.org/cli/commands/user/privacy-request/export/), checked 2026-12-27
- WordPress: ["wp user privacy-request erase"](https://developer.wordpress.org/cli/commands/user/privacy-request/erase/), checked 2026-12-27
- WordPress: ["wp user list"](https://developer.wordpress.org/cli/commands/user/list/) and [`WP_User_Query::prepare_query()`](https://developer.wordpress.org/reference/classes/wp_user_query/prepare_query/) (`search_columns`), checked 2026-12-28
- WordPress: [`wp_create_user_request()`](https://developer.wordpress.org/reference/functions/wp_create_user_request/) (`duplicate_request`) and [`wp_privacy_generate_personal_data_export_file()`](https://developer.wordpress.org/reference/functions/wp_privacy_generate_personal_data_export_file/) (the zip's name, written with `ZipArchive`), checked 2026-12-28
- WordPress: ["Tools Erase Personal Data screen"](https://wordpress.org/documentation/article/tools-erase-personal-data-screen/) (erasure does not reach backups; past erasures respected on a restore), checked 2026-12-27
- WP-CLI: [releases](https://github.com/wp-cli/wp-cli/releases) (3.0.0, which adds the `privacy-request` commands), checked 2026-12-28
- AWS: ["Configuring IAM Identity Center authentication with the AWS CLI"](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sso.html) (the `botocore-client-` approval screen), [`delete-object`](https://docs.aws.amazon.com/cli/latest/reference/s3api/delete-object.html) (`--no-cli-pager`) and [`list-object-versions`](https://docs.aws.amazon.com/cli/latest/reference/s3api/list-object-versions.html), checked 2026-12-28
- GDPR Articles 12(3) and 12(4), read through [an unofficial copy of the GDPR's text](https://gdpr-info.eu/art-12-gdpr/) (EUR-Lex returned an empty page), checked 2026-12-28
