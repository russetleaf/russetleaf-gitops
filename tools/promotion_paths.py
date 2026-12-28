#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""The required check promotion-paths (Phase 1 step 5.3, spec decision 1A).

The GitHub App russetleaf-promotion opens the pull requests that promote a release of
russetleaf-wordpress. Its Contents permission would let a leaked key merge any change
outside .github/workflows once the checks pass, since the ruleset requires no approving
review. This check limits what such a pull request can change to the two references a
promotion moves, and nothing else:

  - apps/wordpress/overlays/onprem/values.yaml: `image.digest`;
  - bootstrap/onprem/wordpress.yaml: `targetRevision` of the source whose repoURL is
    oci://ghcr.io/russetleaf/charts/russetleaf-wordpress.

Each must stay a `sha256:` digest. The files are compared twice, line by line (only
those lines may differ) and as parsed YAML (with duplicate keys refused), against the
merge base, which is what GitHub's squash merge applies.

On every pull request:

  - its base must be `main`. The workflow also runs on `edited`, so a pull request opened
    against another branch and then moved onto `main` is checked again against `main`
    (GitHub: "By default, a workflow only runs when a pull_request event's activity type
    is opened, synchronize, or reopened"). This refusal holds only when this file runs
    from `main`'s code: see the gap below;
  - every commit must be verified by GitHub (the operator signs every commit; Renovate
    and the App commit through GitHub's API, which GitHub signs; a commit pushed with
    the App's token and a made-up author is not verified);
  - a commit authored or committed by the App is allowed only in a pull request the App
    opened.

What this does not stop (pending the operator's decision on what a leaked promotion key
may do, and whether to narrow the App's permissions or add a merge-time control): a key
holder can push a verified commit authored and signed by another GitHub account they
control onto someone else's pull request (Renovate's, or the operator's), which the two
commit rules do not catch; the App's Contents write lets it merge any open pull
request whose required checks pass; and a pull request opened first against a branch
the App made runs this file from that branch, which the App can rewrite (this file is
outside .github/workflows), so it passes, and when its base is then changed to `main`
that pass, attached to the head commit, stands until GitHub queues the `edited` run, so
a script that changes the base and merges at once may merge in that gap (whether
GitHub's merge endpoint accepts it is untested).

The workflow (.github/workflows/promotion-paths.yml) runs this file from the pull
request's base commit, never from its head, and the App has no Workflows permission, so
the App cannot change the check it is held to while the base is `main`.

Usage: tools/promotion_paths.py --repo OWNER/REPO --pr NUMBER (GH_TOKEN in the
environment: contents and pull requests read)
"""
import argparse
import copy
import difflib
import json
import os
import re
import sys
import urllib.parse
import urllib.request

import yaml

BOT = 'russetleaf-promotion[bot]'
VALUES = 'apps/wordpress/overlays/onprem/values.yaml'
APPLICATION = 'bootstrap/onprem/wordpress.yaml'
CHART_REPO = 'oci://ghcr.io/russetleaf/charts/russetleaf-wordpress'
DIGEST = re.compile(r'^sha256:[0-9a-f]{64}$')
# The one line each file may change, and its key
CHANGED_LINE = re.compile(r'^(?P<indent> +)(?P<key>digest|targetRevision): sha256:[0-9a-f]{64}$')
ALLOWED_KEY = {VALUES: 'digest', APPLICATION: 'targetRevision'}
# GitHub's pull request commits endpoint lists at most 250 commits
MAX_COMMITS = 250
API = 'https://api.github.com'


class UniqueKeyLoader(yaml.SafeLoader):
    """A safe loader that refuses a mapping with the same key twice."""


def _construct_mapping(loader, node, deep=False):
    keys = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in keys:
            raise yaml.constructor.ConstructorError(
                None, None, f'duplicate key {key!r}', key_node.start_mark)
        keys.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)


UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def load(text):
    """One YAML document, with duplicate keys refused."""
    return yaml.load(text, Loader=UniqueKeyLoader)


def commit_problems(pr_author, commits):
    """Problems with the commits, for any pull request.

    commits: the pull request commits endpoint's items (author, committer,
    commit.verification).
    """
    problems = []
    for commit in commits:
        sha = commit.get('sha', '?')[:12]
        if not ((commit.get('commit') or {}).get('verification') or {}).get('verified'):
            problems.append(f'commit {sha} is not verified by GitHub (every commit must be signed)')
        logins = {(commit.get(role) or {}).get('login') for role in ('author', 'committer')}
        if BOT in logins and pr_author != BOT:
            problems.append(f'commit {sha} is by {BOT}, in a pull request it did not open')
    return problems


def file_problems(files):
    """Problems with the list of changed files of the App's pull request."""
    problems = []
    for item in files:
        name = item.get('filename')
        if name not in ALLOWED_KEY:
            problems.append(f'{name}: the App may change only {VALUES} and {APPLICATION}')
        elif item.get('status') != 'modified':
            problems.append(f'{name}: {item.get("status")}, not modified')
    if not files:
        problems.append('the pull request changes no file')
    return problems


def line_problems(path, before, after):
    """Problems with the line-by-line change of one file: only its reference line may differ."""
    old, new = before.splitlines(), after.splitlines()
    problems = []
    changed = 0
    matcher = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == 'equal':
            continue
        if tag != 'replace' or i2 - i1 != j2 - j1:
            problems.append(f'{path}: lines added or removed near line {j1 + 1}')
            continue
        for offset in range(i2 - i1):
            a, b = CHANGED_LINE.match(old[i1 + offset]), CHANGED_LINE.match(new[j1 + offset])
            if not (a and b and a['indent'] == b['indent'] and a['key'] == b['key'] == ALLOWED_KEY[path]):
                problems.append(f'{path}: line {j1 + offset + 1} changes more than a {ALLOWED_KEY[path]}')
            else:
                changed += 1
    if changed > 1:
        problems.append(f'{path}: {changed} reference lines changed, only one may be')
    if before.endswith('\n') != after.endswith('\n'):
        problems.append(f'{path}: the final newline changed')
    return problems


def _chart_source(application):
    """The index and the source of the Application whose repoURL is the chart's."""
    sources = ((application or {}).get('spec') or {}).get('sources') or []
    found = [(i, s) for i, s in enumerate(sources) if isinstance(s, dict) and s.get('repoURL') == CHART_REPO]
    if len(found) != 1:
        raise ValueError(f'{len(found)} sources with repoURL {CHART_REPO}, expected 1')
    return found[0]


def yaml_problems(path, before, after):
    """Problems with the parsed change of one file: equal once the reference is put back."""
    try:
        old, new = load(before), load(after)
        if path == VALUES:
            old_ref, new_ref = old['image']['digest'], new['image']['digest']
            masked = copy.deepcopy(new)
            masked['image']['digest'] = old_ref
        else:
            index, source = _chart_source(old)
            new_index, new_source = _chart_source(new)
            if new_index != index:
                return [f'{path}: the chart source moved']
            old_ref, new_ref = source['targetRevision'], new_source['targetRevision']
            masked = copy.deepcopy(new)
            masked['spec']['sources'][index]['targetRevision'] = old_ref
    except (yaml.YAMLError, KeyError, TypeError, ValueError) as error:
        return [f'{path}: {error}']
    problems = []
    if not (isinstance(new_ref, str) and DIGEST.match(new_ref)):
        problems.append(f'{path}: the new reference {new_ref!r} is not a sha256 digest')
    if masked != old:
        problems.append(f'{path}: changes more than the reference')
    return problems


def check(pr_author, commits, files, contents, base_ref='main'):
    """Every problem with the pull request; an empty list passes.

    contents: {path: (text at the merge base, text at the head)} for the changed files
    the App may change. base_ref: the pull request's base branch.
    """
    problems = []
    if base_ref != 'main':
        problems.append(f'the pull request\'s base is {base_ref!r}, not main '
                        '(this check passes only pull requests into main)')
    problems += commit_problems(pr_author, commits)
    if pr_author != BOT:
        return problems
    problems += file_problems(files)
    for path, (before, after) in sorted(contents.items()):
        problems += line_problems(path, before, after)
        problems += yaml_problems(path, before, after)
    return problems


def _get(url, raw=False):
    request = urllib.request.Request(url, headers={
        'Accept': 'application/vnd.github.raw+json' if raw else 'application/vnd.github+json',
        'Authorization': f'Bearer {os.environ["GH_TOKEN"]}',
        'X-GitHub-Api-Version': '2022-11-28',
    })
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read()
    return body.decode() if raw else json.loads(body)


def _pages(url, limit):
    items, page = [], 1
    while len(items) < limit:
        batch = _get(f'{url}?per_page=100&page={page}')
        items += batch
        if len(batch) < 100:
            break
        page += 1
    return items


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--repo', required=True, help='OWNER/REPO')
    parser.add_argument('--pr', required=True, type=int, help='the pull request number')
    args = parser.parse_args(argv)
    repo = f'{API}/repos/{args.repo}'
    pr = _get(f'{repo}/pulls/{args.pr}')
    author = pr['user']['login']
    if pr['commits'] > MAX_COMMITS:
        print(f'promotion-paths: {pr["commits"]} commits, more than the {MAX_COMMITS} GitHub lists')
        return 1
    commits = _pages(f'{repo}/pulls/{args.pr}/commits', MAX_COMMITS)
    files, contents = [], {}
    if author == BOT:
        files = _pages(f'{repo}/pulls/{args.pr}/files', 3000)
        base = _get(f'{repo}/compare/{pr["base"]["sha"]}...{pr["head"]["sha"]}')['merge_base_commit']['sha']
        for item in files:
            path = item.get('filename')
            if path in ALLOWED_KEY and item.get('status') == 'modified':
                quoted = urllib.parse.quote(path)
                contents[path] = (_get(f'{repo}/contents/{quoted}?ref={base}', raw=True),
                                  _get(f'{repo}/contents/{quoted}?ref={pr["head"]["sha"]}', raw=True))
    problems = check(author, commits, files, contents, pr['base']['ref'])
    for problem in problems:
        print(f'::error::{problem}')
    scope = 'the App\'s promotion' if author == BOT else f'opened by {author}'
    print(f'promotion-paths: {len(commits)} commit(s), {scope}: '
          f'{"passed" if not problems else f"{len(problems)} problem(s)"}')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
