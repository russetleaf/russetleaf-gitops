#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Read, compare and move the russetleaf-wordpress image and chart references (step 5.7).

The site's image digest is in an overlay's values (`image.digest` in
apps/wordpress/overlays/<site>/values.yaml) and its chart digest in the Application's
Argo CD native OCI source (`targetRevision` of the source whose repoURL is
oci://ghcr.io/russetleaf/charts/russetleaf-wordpress, in bootstrap/onprem/<app>.yaml); an
Application can also override the image in its own helm.values, valuesObject or
parameters, which the check reads too.
Both are always digests (sha256:<64 hex>); the release workflow in russetleaf-wordpress
signs both with the reusable workflow build.yml's identity.

Subcommands:
  changed --base REV --head REV
      Print, one per line, each russetleaf-wordpress image or chart reference
      (registry/repository@digest) that a file sets at the head revision and did not set
      at the base revision, in any WordPress overlay's values or any WordPress Application
      under bootstrap/onprem/ (its chart source, and the image its value files, values,
      valuesObject and parameters resolve to): what the check verify-references must
      verify with russetleaf-wordpress's identity. Other Applications' charts are not
      listed, since that identity does not apply to them. Reads both revisions with `git
      show`, so it runs from the base branch's copy of this file and never trusts the
      head's code. Fails on an image tag, a reference that is not a digest, a placeholder
      of zeros, a WordPress Application whose chart comes from elsewhere, and any source
      or values form it cannot read (a value file outside the WordPress overlays,
      fileParameters, and a source with plugin, directory, kustomize or any other key
      it does not read).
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
CHART_REPOSITORY = CHART_REPO_URL.removeprefix('oci://')
VALUES_GLOB = re.compile(r'^apps/wordpress/overlays/[^/]+/values\.yaml$')
# The keys of a WordPress Application's source this check reads; any other (plugin,
# directory, kustomize, ...) can render an image it never sees, so it is refused.
SOURCE_KEYS = frozenset({'repoURL', 'targetRevision', 'path', 'chart', 'helm', 'ref', 'name'})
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


def image_settings(mapping):
    """The image keys (repository, digest, tag) one layer of values sets, as a dict."""
    if not isinstance(mapping, dict):
        return {}
    image = mapping.get('image')
    if image is None:
        return {}
    if not isinstance(image, dict):
        raise BadReference(f'image is {image!r}, not a mapping')
    return {key: image[key] for key in ('repository', 'digest', 'tag') if image.get(key) is not None}


def image_from(layers, where):
    """The image reference the layers set, merged in Argo CD's order of precedence (each
    later layer overrides an earlier one), or None when no layer sets a digest."""
    merged = {}
    for layer in layers:
        merged.update(layer)
    if merged.get('tag'):
        raise BadReference(f'{where}: image.tag is set; the site deploys by digest only')
    if merged.get('digest') is None:
        if merged.get('repository'):
            raise BadReference(f'{where}: image.repository is set without image.digest')
        return None
    repository = merged.get('repository', IMAGE_REPOSITORY)
    return f'{repository}@{check_digest(merged["digest"], where)}'


def image_reference(text, where):
    """The image reference a values file sets, or None when it sets no image."""
    try:
        values = yaml.safe_load(text) or {}
    except yaml.YAMLError as error:
        raise BadReference(f'{where}: not valid YAML ({error})') from error
    return image_from([image_settings(values)], where)


def chart_repository(source, where):
    """The OCI repository (registry/path, no scheme) a Helm source's chart comes from, or
    None for a source that is not an OCI Helm chart (a Git path, an HTTP Helm repository).

    Argo CD takes a chart from an OCI registry in two forms: its native OCI source
    (repoURL oci://registry/path/chart, no chart field), and a Helm source whose repoURL
    is a registry path with no scheme (ghcr.io/org/charts) and whose chart field names the
    chart (bootstrap/onprem/mariadb-operator.yaml). An oci:// repoURL with a chart field is
    the same chart as registry/path/chart.
    """
    repo_url = source.get('repoURL')
    if not isinstance(repo_url, str) or not repo_url:
        raise BadReference(f'{where}: a source without a repoURL')
    chart = source.get('chart')
    if chart is not None and (not isinstance(chart, str) or not chart or '/' in chart):
        raise BadReference(f'{where}: the chart {chart!r} is not a chart name')
    if repo_url.startswith('oci://'):
        base = repo_url.removeprefix('oci://').rstrip('/')
        return f'{base}/{chart}' if chart else base
    if '://' in repo_url:
        # A Git repository (a path) or an HTTP(S) Helm repository: not an OCI chart
        return None
    if chart:
        return f'{repo_url.rstrip("/")}/{chart}'
    raise BadReference(f'{where}: the repoURL {repo_url!r} has no scheme and no chart; not a known source form')


def is_wordpress_application(doc, sources):
    """Whether an Application deploys the site: named wordpress or wordpress-<x>, or with a
    source that uses russetleaf-wordpress's chart or a WordPress overlay's values."""
    name = str((doc.get('metadata') or {}).get('name', ''))
    if name == 'wordpress' or name.startswith('wordpress-'):
        return True
    for source in sources:
        if 'russetleaf-wordpress' in str(source.get('repoURL', '')) + str(source.get('chart', '')):
            return True
        for value_file in ((source.get('helm') or {}).get('valueFiles') or []):
            if 'apps/wordpress/' in str(value_file):
                return True
    return False


def helm_layers(helm, where, show_values):
    """The image settings of a WordPress chart source's Helm values, in Argo CD's order
    of precedence, lowest first: valueFiles, values, valuesObject, parameters.

    Every value file must be a WordPress overlay's values in this repository
    ($values/apps/wordpress/overlays/<site>/values.yaml), read with show_values; any other
    file, fileParameters, or a parameter of an image key given as a string with
    forceString are forms this check cannot judge, so they are refused.
    """
    known = {'releaseName', 'valueFiles', 'values', 'valuesObject', 'parameters', 'ignoreMissingValueFiles',
             'passCredentials', 'skipCrds', 'skipSchemaValidation', 'version', 'namespace', 'kubeVersion',
             'apiVersions', 'skipTests'}
    unknown = sorted(set(helm) - known)
    if unknown:
        raise BadReference(f'{where}: helm.{unknown[0]} is not a form this check can judge')
    layers = []
    for value_file in helm.get('valueFiles') or []:
        path = str(value_file).removeprefix('$values/')
        if not str(value_file).startswith('$values/') or not VALUES_GLOB.match(path):
            raise BadReference(f'{where}: the value file {value_file!r} is not a WordPress overlay\'s values '
                               '($values/apps/wordpress/overlays/<site>/values.yaml)')
        text = show_values(path)
        if text is None:
            raise BadReference(f'{where}: the value file {path} does not exist')
        try:
            layers.append(image_settings(yaml.safe_load(text) or {}))
        except yaml.YAMLError as error:
            raise BadReference(f'{path}: not valid YAML ({error})') from error
    if helm.get('values') is not None:
        values = helm['values']
        if isinstance(values, str):
            try:
                values = yaml.safe_load(values) or {}
            except yaml.YAMLError as error:
                raise BadReference(f'{where}: helm.values is not valid YAML ({error})') from error
        layers.append(image_settings(values))
    if helm.get('valuesObject') is not None:
        layers.append(image_settings(helm['valuesObject']))
    parameters = {}
    for parameter in helm.get('parameters') or []:
        name = str(parameter.get('name', ''))
        if name == 'image' or name.startswith('image.'):
            key = name.removeprefix('image.')
            if key not in ('repository', 'digest', 'tag'):
                raise BadReference(f'{where}: the parameter {name} is not a form this check can judge')
            parameters[key] = parameter.get('value')
    layers.append({key: value for key, value in parameters.items() if value not in (None, '')})
    return layers


def application_references(text, where, show_values=lambda path: None):
    """The russetleaf-wordpress references (registry/repository@digest) the Applications
    of a file set: the chart of each WordPress Application's chart source, and the image
    its values resolve to (the overlay's values file, then the Application's own values,
    valuesObject and parameters, which override it).

    Only russetleaf-wordpress's references are listed, since only they carry its build
    workflow's signature; another chart is not this check's to verify, but a WordPress
    Application whose chart comes from anywhere else, or a source form this check cannot
    read, is refused rather than skipped.
    """
    references = []
    try:
        docs = list(yaml.safe_load_all(text))
    except yaml.YAMLError as error:
        raise BadReference(f'{where}: not valid YAML ({error})') from error
    for doc in docs:
        if not isinstance(doc, dict) or doc.get('kind') != 'Application':
            continue
        spec = doc.get('spec') or {}
        sources = list(spec.get('sources') or []) + ([spec['source']] if spec.get('source') else [])
        if not is_wordpress_application(doc, sources):
            continue
        charts = 0
        for source in sources:
            if not isinstance(source, dict):
                raise BadReference(f'{where}: a WordPress Application\'s source is not a mapping')
            unknown = sorted(set(source) - SOURCE_KEYS)
            if unknown:
                # plugin, directory, kustomize and any other key can render images this check never sees
                raise BadReference(f'{where}: source.{unknown[0]} in a WordPress Application is not a form this '
                                   'check can judge')
            helm = source.get('helm') or {}
            repository = chart_repository(source, where)
            if repository is None:
                if source.get('chart') or helm.get('parameters') or helm.get('values') or helm.get('valuesObject'):
                    raise BadReference(f'{where}: a WordPress Application\'s chart must come from '
                                       f'{CHART_REPO_URL}, not {source.get("repoURL")}')
                continue
            if repository != CHART_REPOSITORY:
                raise BadReference(f'{where}: a WordPress Application\'s chart must come from {CHART_REPO_URL}, '
                                   f'not {repository}')
            charts += 1
            references.append(f'{repository}@{check_digest(source.get("targetRevision"), where)}')
            image = image_from(helm_layers(helm, where, show_values), where)
            if image is not None:
                references.append(image)
        if charts != 1:
            raise BadReference(f'{where}: a WordPress Application must have exactly one chart source, '
                               f'from {CHART_REPO_URL}; it has {charts}')
    return references


def chart_references(text, where):
    """The russetleaf-wordpress chart references of a file's Applications."""
    return [ref for ref in application_references(text, where) if ref.startswith(CHART_REPOSITORY + '@')]


def value_files_of(text):
    """The repository paths of the value files a file's Applications name ($values/...)."""
    paths = []
    try:
        docs = list(yaml.safe_load_all(text))
    except yaml.YAMLError:
        return paths
    for doc in docs:
        if not isinstance(doc, dict) or doc.get('kind') != 'Application':
            continue
        spec = doc.get('spec') or {}
        for source in list(spec.get('sources') or []) + ([spec['source']] if spec.get('source') else []):
            for value_file in ((source.get('helm') or {}).get('valueFiles') or []):
                if str(value_file).startswith('$values/'):
                    paths.append(str(value_file).removeprefix('$values/'))
    return paths


def references_in(path, text, show_values=lambda path: None):
    """The references one file sets, by its kind (a WordPress overlay or an Application)."""
    if VALUES_GLOB.match(path):
        reference = image_reference(text, path)
        return [reference] if reference else []
    if APPLICATIONS.match(path):
        return application_references(text, path, show_values)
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
    verified again in production's, as the promotion pull request's check must. An
    Application is read again when it or any value file it names changed, since its
    image comes from both.
    """
    found = []
    for path in files(head):
        text = show(head, path)
        if text is None:
            continue
        old = show(base, path)
        inputs_changed = old != text or any(show(base, value) != show(head, value) for value in value_files_of(text))
        if not inputs_changed:
            # An unchanged file sets nothing new (and may still hold a placeholder)
            continue
        before = set()
        if old is not None:
            try:
                before.update(references_in(path, old, lambda value: show(base, value)))
            except BadReference:
                # The base may hold a placeholder; only the head's references must be real.
                pass
        for reference in references_in(path, text, lambda value: show(head, value)):
            if reference not in before and reference not in found:
                found.append(reference)
    return found


def read_pair(values_path, application_path):
    """The image and chart references a values file and its Application set."""
    image = image_reference(Path(values_path).read_text(), values_path)

    def show_values(path):
        """A value file the Application names, read from the working tree (the repository's root)."""
        return Path(path).read_text() if Path(path).is_file() else None

    references = application_references(Path(application_path).read_text(), application_path, show_values)
    charts = [ref for ref in references if ref.startswith(CHART_REPOSITORY + '@')]
    images = [ref for ref in references if not ref.startswith(CHART_REPOSITORY + '@')]
    if image is None or len(charts) != 1:
        raise BadReference(f'{values_path} and {application_path} must set one image and one chart digest')
    if any(other != image for other in images):
        # The Application overrides the values file's image: a bump of the values file would not move it
        raise BadReference(f'{application_path} resolves the image to {images[0]}, not {values_path}\'s {image}')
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
