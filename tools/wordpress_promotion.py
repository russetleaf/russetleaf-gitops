#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Read, compare and move the russetleaf-wordpress image and chart references (step 5.7).

The site's image digest is in an overlay's values (`image.digest` in
apps/wordpress/overlays/<site>/values.yaml) and its chart digest in the Application's
Argo CD native OCI source (`targetRevision` of the source whose repoURL is
oci://ghcr.io/russetleaf/charts/russetleaf-wordpress, in bootstrap/onprem/<app>.yaml).
Both are always digests (sha256:<64 hex>); the release workflow in russetleaf-wordpress
signs both with the reusable workflow build.yml's identity.

Subcommands:
  changed --base REV --head REV
      Print, one per line, each image or chart reference (registry/repository@digest)
      that a file sets at the head revision and did not set at the base revision, in any
      WordPress overlay's values or any Application under bootstrap/onprem/: what the check
      verify-references must verify. Reads both revisions with `git show`, so it runs
      from the base branch's copy of this file and never trusts the head's code. Fails on
      an image tag, a reference that is not a digest, or a placeholder of zeros.
  read --values FILE --application FILE
      Print the image and chart references the two files set, as JSON
      ({"image": ..., "chart": ...}).
  bump --image REF --chart REF --to-values FILE --to-application FILE
      Set the files' image and chart digests to those of the two references (what
      staging tested), changing only the two digest strings, so comments and layout
      stay; prints "bumped", or "unchanged" when the files already have both.
  body --version V --image REF --chart REF --old-image REF --old-chart REF
       --staging-run URL --results FILE [--schema-change OLD NEW]
      Print the production pull request's body, from russetleaf-gitops' template, with
      the staging results (FILE, Markdown from staging-test's artifact) and the Change
      section filled in.

Usage: tools/wordpress_promotion.py <subcommand> [options]
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

IMAGE_REPOSITORY = 'ghcr.io/russetleaf/russetleaf-wordpress'
CHART_REPO_URL = 'oci://ghcr.io/russetleaf/charts/russetleaf-wordpress'
VALUES_GLOB = re.compile(r'^apps/wordpress/overlays/[^/]+/values\.yaml$')
APPLICATIONS = re.compile(r'^bootstrap/onprem/[^/]+\.yaml$')
DIGEST = re.compile(r'^sha256:[0-9a-f]{64}$')
PLACEHOLDER = 'sha256:' + '0' * 64


class BadReference(Exception):
    """A reference that is not a usable digest."""


def check_digest(digest, where):
    """The digest, if it is a real sha256 digest; otherwise a BadReference."""
    if not isinstance(digest, str) or not DIGEST.match(digest):
        raise BadReference(f'{where}: {digest!r} is not a digest (sha256:<64 hex>)')
    if digest == PLACEHOLDER:
        raise BadReference(f'{where}: the digest is still the placeholder of zeros')
    return digest


def image_reference(text, where):
    """The image reference a values file sets, or None when it sets no image."""
    values = yaml.safe_load(text) or {}
    image = values.get('image')
    if not image:
        return None
    if image.get('tag'):
        raise BadReference(f'{where}: image.tag is set; the site deploys by digest only')
    repository = image.get('repository', IMAGE_REPOSITORY)
    digest = image.get('digest')
    if digest is None:
        return None
    return f'{repository}@{check_digest(digest, where)}'


def chart_references(text, where):
    """The chart references (registry/repository@digest) of a file's Applications.

    Every Argo CD native OCI source (repoURL oci://...) counts, not only
    russetleaf-wordpress's, so a source moved to another chart is verified too.
    """
    references = []
    for doc in yaml.safe_load_all(text):
        if not doc or doc.get('kind') != 'Application':
            continue
        spec = doc.get('spec') or {}
        sources = spec.get('sources') or ([spec['source']] if spec.get('source') else [])
        for source in sources:
            repo_url = str(source.get('repoURL', ''))
            if not repo_url.startswith('oci://'):
                continue
            revision = source.get('targetRevision')
            references.append(f'{repo_url.removeprefix("oci://")}@{check_digest(revision, where)}')
    return references


def references_in(path, text):
    """The references one file sets, by its kind (a WordPress overlay or an Application)."""
    if VALUES_GLOB.match(path):
        reference = image_reference(text, path)
        return [reference] if reference else []
    if APPLICATIONS.match(path):
        return chart_references(text, path)
    return []


def git_show(revision, path):
    """A file's text at a revision, or None when it does not exist there."""
    result = subprocess.run(['git', 'show', f'{revision}:{path}'], capture_output=True, text=True, check=False)
    return result.stdout if result.returncode == 0 else None


def git_files(revision):
    """The files of a revision that can hold a reference."""
    names = subprocess.run(['git', 'ls-tree', '-r', '--name-only', revision], capture_output=True, text=True,
                           check=True).stdout.splitlines()
    return [name for name in names if VALUES_GLOB.match(name) or APPLICATIONS.match(name)]


def changed(base, head, show=git_show, files=git_files):
    """The references head sets in a file that the same file did not set in base.

    Compared file by file, so a digest moved from staging's files to production's is
    verified again in production's, as the promotion pull request's check must.
    """
    found = []
    for path in files(head):
        text = show(head, path)
        if text is None:
            continue
        before = set()
        old = show(base, path)
        if old == text:
            # An unchanged file sets nothing new (and may still hold a placeholder)
            continue
        if old is not None:
            try:
                before.update(references_in(path, old))
            except BadReference:
                # The base may hold a placeholder; only the head's references must be real.
                pass
        for reference in references_in(path, text):
            if reference not in before and reference not in found:
                found.append(reference)
    return found


def read_pair(values_path, application_path):
    """The image and chart references a values file and its Application set."""
    image = image_reference(Path(values_path).read_text(), values_path)
    charts = [ref for ref in chart_references(Path(application_path).read_text(), application_path)
              if ref.startswith(CHART_REPO_URL.removeprefix('oci://') + '@')]
    if image is None or len(charts) != 1:
        raise BadReference(f'{values_path} and {application_path} must set one image and one chart digest')
    return {'image': image, 'chart': charts[0]}


def replace_once(path, old, new):
    """Replace the one occurrence of old with new in a file; fail unless there is exactly one."""
    text = Path(path).read_text()
    count = text.count(old)
    if count != 1:
        raise BadReference(f'{path}: expected the digest {old} once, found it {count} times')
    Path(path).write_text(text.replace(old, new))


def bump(image, chart, to_values, to_application):
    """Set a values file's image digest and its Application's chart digest to those of the
    given references; whether anything changed. Each reference must name the repository
    the target already uses, so a promotion can move a digest but never the source."""
    target = read_pair(to_values, to_application)
    moved = False
    for key, reference, path in (('image', image, to_values), ('chart', chart, to_application)):
        repository, _, new = reference.partition('@')
        check_digest(new, f'the {key} reference {reference}')
        current_repository, _, old = target[key].partition('@')
        if repository != current_repository:
            raise BadReference(f'{path}: the {key} is {current_repository}, not {repository}')
        if old != new:
            replace_once(path, old, new)
            moved = True
    return moved


def body(args):
    """The production pull request's body."""
    results = Path(args.results).read_text().strip() if args.results else ''
    schema = args.schema_change
    if schema:
        risk = ('high: the release changes WordPress\'s database schema ($wp_db_version '
                f'{schema[0]} to {schema[1]}), so rolling back means restoring the database')
        window = ('set by the operator before merging (a maintenance window, in New York time); '
                  'the label schema-change keeps this pull request out of any auto-merge')
        rollback = ('revert this pull request; the code alone cannot go back past a schema upgrade, so '
                    'the rollback runbooks\' schema-change path applies: restore the dump the PreSync '
                    'backup wordpress-presync took minutes before this rollout, or fix forward')
    else:
        risk = 'medium: it changes the site; no change to $wp_db_version'
        window = 'when merged'
        rollback = ('revert this pull request; Argo CD rolls back to the previous image and chart in a few '
                    'minutes, after a fresh PreSync backup')
    lines = [
        '## Summary',
        '',
        f'Promotes russetleaf-wordpress {args.version} to production (russetleaf.dev), after it passed '
        'staging. Opened by the promotion pipeline (`staging-promotion`, job `promote-to-prod`); '
        'the image and chart are the digests staging ran, and the check verify-references verifies '
        'their signatures again on this pull request.',
        '',
        f'- **Image:** `{args.old_image}` to `{args.image}`',
        f'- **Chart:** `{args.old_chart}` to `{args.chart}`',
        f'- **Release notes:** https://github.com/russetleaf/russetleaf-wordpress/releases/tag/{args.version}',
        '',
        '## Staging results',
        '',
        f'From the staging run (visible to the operator only): {args.staging_run}',
        '',
        results or '_staging-test attached no summary._',
        '',
        '## Links',
        '',
        '- **Issue:** none',
        '- **Spec:** https://docs.russetleaf.dev/specs/phase-1/5.7-promotion-pipeline/',
        '',
        '## Change',
        '',
        '- **Type:** normal (step 5.7, decision 2A: the operator merges the first three promotions, '
        'and every schema-change promotion)',
        f'- **Risk:** {risk}',
        '- **Impact:** the site runs the new image and chart; a failure shows as failed readiness checks, '
        'errors on russetleaf.dev, or alerts in #rl-critical; no change to security controls or personal data',
        '- **Tested:** the required checks, and the staging run above (smoke tests, ZAP, the soak) on a '
        'scrubbed copy of production\'s data',
        f'- **Rollback:** {rollback}',
        f'- **Window:** {window}',
        '- **Verified:** after the merge, a comment saying what showed the change worked, or that it was '
        'rolled back',
        '',
        '## Checklist',
        '',
        '- [x] **Docs updated, or not needed:** not needed for a promotion',
        '- [x] **Decisions recorded,** or none made: none made',
        '- [x] **Deferred work recorded,** or none: none',
        '- [ ] **Checks pass locally:** not run; a bot\'s pull request relies on CI\'s required checks',
        '',
    ]
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    p_changed = sub.add_parser('changed')
    p_changed.add_argument('--base', required=True)
    p_changed.add_argument('--head', required=True)
    p_read = sub.add_parser('read')
    p_read.add_argument('--values', required=True)
    p_read.add_argument('--application', required=True)
    p_bump = sub.add_parser('bump')
    for name in ('--image', '--chart', '--to-values', '--to-application'):
        p_bump.add_argument(name, required=True)
    p_body = sub.add_parser('body')
    for name in ('--version', '--image', '--chart', '--old-image', '--old-chart', '--staging-run'):
        p_body.add_argument(name, required=True)
    p_body.add_argument('--results')
    p_body.add_argument('--schema-change', nargs=2, metavar=('OLD', 'NEW'))
    args = parser.parse_args(argv)
    try:
        if args.command == 'changed':
            for reference in changed(args.base, args.head):
                print(reference)
        elif args.command == 'read':
            print(json.dumps(read_pair(args.values, args.application)))
        elif args.command == 'bump':
            print('bumped' if bump(args.image, args.chart, args.to_values, args.to_application) else 'unchanged')
        else:
            print(body(args))
    except BadReference as error:
        print(f'error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
