# Runbook: a data-subject request

- **Alert:** none (a runbook for a situation, not an alert)
- **Severity:** warning: a request with a deadline of one month, not an outage; a request that shows a breach is declared an incident under [Escalation](#escalation)
- **Components:** WordPress (WP-CLI's personal-data tools), the media bucket, the `privacy@russetleaf.dev` group
- **Related decisions:** [ADR 1036](https://docs.russetleaf.dev/phase-1-russetleaf-dev/adr/1036-compliance-frameworks-and-privacy/)

> [!IMPORTANT]
> Drafted on 2026-12-28, before the step 5.12 build. Its commands were checked by the verifier on 2026-12-28, except those added the same day after the review (the request list and delete, the comment deletion, correction and objection commands, and the sign-in checks), which go to the verifier before it is handed over; it is not yet rehearsed. Five parts it relies on are not built, not yet confirmed or not yet decided:
>
> - the erasure log and its commands (step 5.12 decision 4);
> - the place where exports are written (step 5.2 decision 8, pending): until it is set, WordPress refuses every export with "Personal-data exports are off: …";
> - whether WordPress's zip file can be written through S3-Uploads' stream wrapper at all: no WordPress, S3-Uploads or PHP page says so, so one end-to-end `wp user privacy-request export` against the Compose stack (Moto) runs before this runbook is first used;
> - the privacy address's **Send mail as** setting ([Google Workspace setup guide](https://docs.russetleaf.dev/phase-1-russetleaf-dev/setup/google-workspace/#part-8-replies-from-the-privacy-address));
> - what an erasure does to a comment (step 5.12 decision 15, pending): the plan's Test says an erasure **removes** the person's data, so until the decision is answered this runbook deletes the person's comments after WordPress's eraser runs; WordPress's eraser on its own anonymizes a comment and keeps its text, and the runbook changes to that if decision 15 is answered that way.

## Summary

Someone asks, usually by email to `privacy@russetleaf.dev`, for a copy of the personal data RussetLeaf holds about them (access), for it to be erased, corrected or no longer used, or for a copy they can take elsewhere. The operator confirms who is asking, finds the data with the [record of processing](https://docs.russetleaf.dev/privacy/record-of-processing/), and answers within **one month** of receiving the request, a time that can be extended by two further months, provided the person is told within the first month (GDPR Article 12(3), quoted under [Impact](#impact)). The answer comes from `privacy@russetleaf.dev`, never from a personal address.

The data that matters is in the WordPress database: comments (name, email address, URL, IP address, user agent, text) and, for admins, user accounts. WordPress's own personal-data tools export and erase it, run through WP-CLI, and the person's comments are then deleted (pending step 5.12 decision 15). WordPress's admin screens for the same tools are not used: their confirmation link points at `/wp-login.php`, behind Cloudflare Access, which a visitor cannot pass, and their download links point at `media.russetleaf.dev`, which refuses the export files.

What cannot be erased at once is said in every answer: locked backups keep the data until they expire (up to 12 months for the monthly copies), and the erasure is re-applied after any restore from them ([After a restore](#after-a-restore)); logs and alerts expire on their own schedule.

## Symptoms

- An email to `privacy@russetleaf.dev` (the Gmail label `privacy`), or to `security@russetleaf.dev` or the operator, asking for access, erasure, correction, restriction, objection or a portable copy.
- A request in a comment: it is not published; the operator replies by email to the comment's address.

## Impact

| Request | Deadline | What the person gets |
|---|---|---|
| Access, or a portable copy | One month (extendable by two, with notice in the first month) | The zip WordPress builds of everything it holds about the address, and a list of where else their data may be (logs, backups) with the retention of each, from the record of processing |
| Erasure | One month | Their comments removed, as the plan's Test reads (pending step 5.12 decision 15); the statement that locked backups expire on their own and the erasure is re-applied after any restore |
| Correction | One month | The corrected comment or account details |
| Objection or restriction | One month | Their comments unpublished, or erased, as they ask |

The deadline is GDPR Article 12(3), word for word:

> "The controller shall provide information on action taken on a request under Articles 15 to 22 to the data subject without undue delay and in any event within one month of receipt of the request. That period may be extended by two further months where necessary, taking into account the complexity and number of the requests. The controller shall inform the data subject of any such extension within one month of receipt of the request, together with the reasons for the delay. Where the data subject makes the request by electronic form means, the information shall be provided by electronic means where possible, unless otherwise requested by the data subject."

A request is free of charge (Article 12(5)). One that is manifestly unfounded or excessive may be refused (Article 12(5)); the reply then gives, within one month, the reason, the possibility of complaining to a supervisory authority and the possibility of seeking a judicial remedy (Article 12(4)).

## Checks

Do these before anything is exported or erased.

1. **Record the request:** apply the Gmail label `privacy` to the message, and note the date it arrived; the deadline runs from that date.

    **Expected:** the message shows the label `privacy` in Gmail, and the date it arrived, from its header, is noted with the deadline one month later.

2. **Confirm who is asking.** Reply from `privacy@russetleaf.dev` to the address the data is held under, asking the person to confirm the request by replying from it. A confirmed reply from that address is enough for comments, which hold nothing but what the person typed; ask for nothing more than is needed. A request for an address other than the sender's waits until that address confirms.

    **Expected:** a reply from the address the data is held under, in the same thread, confirming the request. Without it, nothing is exported or erased.

3. **Bring up the tunnel and check the cluster,** in the operator's own terminal. `nmcli` asks for nothing (NetworkManager holds the tunnel's key). If the kubeconfig's sign-in has expired, `kubectl` opens the browser for the Google sign-in through Dex (step 4.7), which asks, in the order it shows them, for the account's email address and its password, both in the Bitwarden item `Google Workspace russetleaf - operator login`, then a touch of a YubiKey, the account's 2-Step Verification key:

    ```bash
    nmcli -t -f NAME connection show --active | grep -x rl-onprem-vpn || nmcli connection up rl-onprem-vpn
    kubectl config current-context
    kubectl -n wordpress get deploy wordpress
    ```

    **Expected:** `rl-onprem-vpn` (or a line starting `Connection successfully activated (D-Bus active path:`), then `rl-onprem`, then the `wordpress` Deployment with every replica in `READY`. Each `kubectl exec` in this runbook fires `KubeExecIntoProdPod` in `#rl-security` (step 4.6), as designed; the operator notes the request's date in the alert's thread, without the address.

4. **Enter the address,** in a block of its own, since `read` prompts: `Requester's email address:` asks for the address the data is held under, typed or pasted from the request; nothing is shown on a command line:

    ```bash
    read -r -p "Requester's email address: " RL_EMAIL
    ```

    **Expected:** the prompt returns with no message.

5. **Find the data:** check WP-CLI's version and list what WordPress holds under the address:

    ```bash
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp cli version
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- \
      wp comment list --author_email="${RL_EMAIL}" --fields=comment_ID,comment_date,comment_approved,comment_post_ID
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- \
      wp user list --search="${RL_EMAIL}" --search_columns=user_email --fields=ID,user_login,user_email
    ```

    **Expected:** `WP-CLI 3.0.0` or a later version (the `privacy-request` commands were added in WP-CLI 3.0.0); a table of the person's comments, if any; and an empty user list for a visitor (a user is listed only for an admin). Nothing found means WordPress holds no data under that address; the answer says so, with the logs' and backups' retention.

## Likely causes

- **A visitor who commented** wants a copy of what is held, or the comment and their details removed.
- **Someone checking** what the site keeps about them, often after reading the privacy notice.
- **A breach notice** from the project, which prompts the people told to ask what was held ([personal data breach runbook](https://docs.russetleaf.dev/runbooks/personal-data-breach/)).
- **A mistaken or fraudulent request:** an address the project does not hold, or someone asking about another person's address, which [Checks](#checks) step 2 catches.

## Fixes

Every fix is a **command** run from the workstation, in the terminal that ran [Checks](#checks), with `RL_EMAIL` set. It changes data in WordPress and the media bucket, not configuration, so no pull request follows; what was run, and when, is recorded in the request's Gmail thread instead of an incident thread.

### Access, or a portable copy

**Risk:** medium: the zip holds the person's data, and sent to anyone but the confirmed address it is a personal data breach. **Reversible:** the export is (the zip is deleted in step 5); the email, once sent, is not. **Git change or command:** command.

1. **Export:** create a confirmed request and run WordPress's exporters for it. WP-CLI's `export` "Runs all registered data exporters for the email address associated with the request, generates a ZIP file containing the data, then marks the request as completed.", and prints the zip's path:

    ```bash
    RL_REQUEST_ID="$(kubectl -n wordpress exec deploy/wordpress -c wordpress -- \
      wp user privacy-request create "${RL_EMAIL}" export_personal_data --status=confirmed --porcelain)"
    RL_EXPORT_PATH="$(kubectl -n wordpress exec deploy/wordpress -c wordpress -- \
      wp user privacy-request export "${RL_REQUEST_ID}" 2>&1 | sed -n 's/^Success: Exported personal data to: //p')"
    echo "Request ${RL_REQUEST_ID}: ${RL_EXPORT_PATH}"
    ```

    **Expected:** `Request <number>: s3://<media-bucket>/wp-personal-data-exports/wp-personal-data-file-<…>.zip` under step 5.2 decision 8's option A, or `…/uploads/wp-personal-data-exports/…` under option B. The file name follows WordPress core (`wp-personal-data-file-` and a random 32-character string); WP-CLI's own example shows a different name, so the screen is the check. `Personal-data exports are off: …` means decision 8 is not yet set. An empty path means the export failed: run the `export` line again without the `sed`, with the same `RL_REQUEST_ID`, to see its message. Do not run the `create` line again: WordPress refuses a second request for the same address while the first is incomplete ("An incomplete personal data request for this email address already exists."), so `RL_REQUEST_ID` would come back empty.

2. **Only if `RL_REQUEST_ID` came back empty:** an earlier request for the address is still incomplete. List the requests, then delete the earlier one by its ID (the `ID` column of its row, typed in place of `<request-id>`) and run step 1 again:

    ```bash
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp user privacy-request list --fields=ID,user_email,action_name,status
    ```

    **Expected:** a table with a row for the address whose `status` is `request-pending` or `request-confirmed`, with its `ID`.

    ```bash
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp user privacy-request delete <request-id>
    ```

    **Expected:** `Success: Deleted 1 of 1 privacy requests.`

3. **Sign in to AWS** as `rl-onprem-admin`, the account `russetleaf-onprem` (which owns the media bucket) with the `admin` permission set, whose rights include `s3:GetObject`, `s3:ListBucketVersions` and `s3:DeleteObjectVersion` on the bucket. First check whether the sign-in is still valid:

    ```bash
    aws sts get-caller-identity --profile rl-onprem-admin --query Arn --output text
    ```

    **Expected:** `arn:aws:sts::<account-id>:assumed-role/AWSReservedSSO_admin_<suffix>/<user>`. Only if it fails (an expired or missing token), sign in, in a block of its own, since it waits for the browser:

    ```bash
    aws sso login --sso-session russetleaf
    ```

    It opens the AWS access portal, `https://russetleaf.awsapps.com/start`, which asks, in the order it shows them, for the IAM Identity Center user's name and its password, both in the Bitwarden item `AWS Identity Center russetleaf - operator login`, then a touch of a YubiKey, its MFA device, and then, if it appears, an approval screen on which the client name begins with `botocore-client-`. AWS's documentation does not name that screen's approval button; it is the button that allows the access request on the screen showing that name. **Expected:** the terminal prints `Successfully logged into Start URL: https://russetleaf.awsapps.com/start`; run the `get-caller-identity` check again, with the same expected result.

4. **Download it to memory, not to disk, and send it:**

    ```bash
    aws s3 cp "${RL_EXPORT_PATH}" "/dev/shm/rl-privacy-export-${RL_REQUEST_ID}.zip" --profile rl-onprem-admin
    ls -l "/dev/shm/rl-privacy-export-${RL_REQUEST_ID}.zip"
    ```

    **Expected:** a `download:` line, then the zip listed, with a size above zero.

    Then, in Gmail, reply in the request's thread with `privacy@russetleaf.dev` on the **From** line, attaching `/dev/shm/rl-privacy-export-<request-id>.zip`, with the list of the other places their data may be and the retention of each, from the record of processing, and select **Send**. **Expected:** the message is in **Sent**, from `privacy@russetleaf.dev`, to the confirmed address, with the zip attached.

5. **Delete every copy:** the local file, then every version of the object in the bucket, since the media bucket is versioned and a plain delete would leave the zip as a noncurrent version for 90 days:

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
    ls "/dev/shm/rl-privacy-export-${RL_REQUEST_ID}.zip" 2>&1
    ```

    **Expected:** one `{"VersionId": …}` response per version deleted, then `0`, then `No such file or directory`. Whether the daily copies of the media bucket (the Backup account's replicas and the R2 copy, step 2.5) also took the zip depends on the prefix those copies cover; until step 2.5 settles it, the answer to the person does not say the zip is gone from every copy.

### Erasure

**Risk:** high: it cannot be undone, and run for the wrong address it erases another person's data, so it runs only after [Checks](#checks) step 2's confirmation. **Reversible:** no: the erased details and the deleted comments come back only with a restore of the whole database, after which the erasure is applied again ([After a restore](#after-a-restore)). **Git change or command:** command.

> [!NOTE]
> Pending step 5.12 decision 15. The plan's Test says an erasure **removes** the person's data, so step 1 deletes the person's comments after WordPress's eraser has run. WordPress's eraser on its own anonymizes each comment (author "Anonymous"; email address, URL and user agent emptied; IP address masked) and keeps its text; if decision 15 is answered that way, the deletion is taken out of step 1 and this note is replaced.

1. **Erase.** First record the IDs of the person's comments, since the eraser empties their email address and the list cannot find them afterwards; then create a confirmed request and run WordPress's erasers for it. WP-CLI's `erase` "Runs all registered data erasers for the email address associated with the request, then marks the request as completed.":

    ```bash
    RL_COMMENT_IDS="$(kubectl -n wordpress exec deploy/wordpress -c wordpress -- \
      wp comment list --author_email="${RL_EMAIL}" --format=ids)"
    echo "Comments: ${RL_COMMENT_IDS:-none}"
    RL_REQUEST_ID="$(kubectl -n wordpress exec deploy/wordpress -c wordpress -- \
      wp user privacy-request create "${RL_EMAIL}" remove_personal_data --status=confirmed --porcelain)"
    echo "Request: ${RL_REQUEST_ID:-none}"
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp user privacy-request erase "${RL_REQUEST_ID}"
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- \
      wp comment list --author_email="${RL_EMAIL}" --format=count
    ```

    **Expected:** `Comments:` with the same IDs [Checks](#checks) step 5 listed (or `none`), `Request: <number>`, `Success: Erased personal data for request <number>.`, then `0`: no comment is left under the address. If `Request: none` is printed, an earlier request for the address is still incomplete: list and delete it as in [Access](#access-or-a-portable-copy) step 2, then run this step again.

2. **Delete the person's comments** (pending decision 15, as the note above says), only when step 1 listed any:

    ```bash
    if [ -n "${RL_COMMENT_IDS}" ]; then
      # shellcheck disable=SC2086 # the IDs are split into one argument each
      kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp comment delete ${RL_COMMENT_IDS} --force
      kubectl -n wordpress exec deploy/wordpress -c wordpress -- \
        wp comment list --comment__in="${RL_COMMENT_IDS// /,}" --format=count
    else
      echo "No comments to delete"
    fi
    ```

    **Expected:** `Success: Deleted comment <id>.` for each ID, then `0`; or `No comments to delete`.

3. **Record the erasure in the erasure log,** with the erasure log's command (step 5.12 decision 4: a keyed hash of the address in `rl/onprem/wordpress/erasure-log`, never the address itself). The command and its expected output are added here when the erasure log is built.
4. **Clear the rest that can be cleared:** in Slack, search for the address, and delete each message that quotes it (the message's **More actions** menu, then **Delete message**, then **Delete** in the dialog). Logs in Loki, Cloudflare and Tempo expire within their retention (7 or 90 days, 31 days, 3 days) and are not edited.

    **Expected:** the search for the address in Slack returns no messages.

5. **Answer:** in Gmail, reply in the request's thread with `privacy@russetleaf.dev` on the **From** line, saying what was erased, what remains until it expires (the locked backups, up to 12 months, and the logs), and that the erasure is re-applied after any restore, and select **Send**.

    **Expected:** the message is in **Sent**, from `privacy@russetleaf.dev`, to the confirmed address.

### Correction, objection or restriction

**Risk:** low: one comment is changed, and only after [Checks](#checks) step 2's confirmation. **Reversible:** yes: a correction by another update, with the old value written in the request's Gmail thread before the change; an unapproved comment by the objection's command with `approve` in place of `unapprove`. **Git change or command:** command.

Each command takes the comment's ID from [Checks](#checks) step 5, typed in place of `<comment-id>`, and, for a correction, the new value in place of `<new value>`, inside the single quotes.

- **Correction** of the name (`--comment_author`), or of the URL or the text with `--comment_author_url=` or `--comment_content=` in its place:

    ```bash
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp comment get <comment-id> --fields=comment_author,comment_author_url
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp comment update <comment-id> --comment_author='<new value>'
    ```

    **Expected:** a table with the old values, then `Success: Updated comment <comment-id>.`

- **Objection or restriction:** take the comment off the site and keep it; erasure, above, removes the person's details:

    ```bash
    kubectl -n wordpress exec deploy/wordpress -c wordpress -- wp comment unapprove <comment-id>
    ```

    **Expected:** `Success: Unapproved comment <comment-id>.`

### After a restore

**Risk:** medium: until it runs, the restored database holds data that was erased. **Reversible:** no: it erases again. **Git change or command:** command.

Every restore of the WordPress database (`rollback-data.md` in this folder, when it is written; bootstrap step 8 of the [disaster recovery plan](https://docs.russetleaf.dev/phase-1-russetleaf-dev/disaster-recovery/); step 5.6's staging scrub) can bring back data that was erased. Before the restored site serves visitors, the erasure log's re-apply command runs every logged erasure again against the restored database. The command and its expected output are added here when the erasure log is built.

### Closing the request

**Risk:** none. **Reversible:** yes. **Git change or command:** neither: a note in Gmail and the terminal's variables cleared.

Record in the request's Gmail thread the date of the answer and what was done; the thread is the record that the request was answered. How long the request and its correspondence are kept is not yet set (an open question in the [record of processing](https://docs.russetleaf.dev/privacy/record-of-processing/#processing)). Then clear the terminal's variables:

```bash
unset RL_EMAIL RL_REQUEST_ID RL_EXPORT_PATH RL_BUCKET RL_KEY RL_COMMENT_IDS
env | grep -c '^RL_'
```

**Expected:** `0`.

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
- European Union: [Regulation (EU) 2016/679 (GDPR)](https://eur-lex.europa.eu/eli/reg/2016/679/oj), Articles 12(3), 12(4) and 12(5), read on EUR-Lex 2026-12-28
- WP-CLI: ["wp comment delete"](https://developer.wordpress.org/cli/commands/comment/delete/), ["wp comment list"](https://developer.wordpress.org/cli/commands/comment/list/), ["wp comment update"](https://developer.wordpress.org/cli/commands/comment/update/), ["wp comment unapprove"](https://developer.wordpress.org/cli/commands/comment/unapprove/) ["wp user privacy-request list"](https://developer.wordpress.org/cli/commands/user/privacy-request/list/) and ["wp user privacy-request delete"](https://developer.wordpress.org/cli/commands/user/privacy-request/delete/) (their success messages), checked 2026-12-28
