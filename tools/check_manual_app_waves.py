#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""List manual Argo CD Applications below the highest sync wave of their root (I1-215).

Argo CD's values here restore the health check for Applications, so an auto-syncing
root starts a sync wave only once every Application of the earlier waves is `Healthy`.
A manual Application (no `syncPolicy.automated`) left `Missing`, `Progressing` or
`Degraded` in a wave below the highest one therefore holds every later wave. Manual
Applications are allowed, but the pull request that adds or changes one is followed,
as soon as it merges, by a manual sync of it or a check that it is `Healthy` (step 3.1
spec in russetleaf-docs, "A manual Application below the highest wave holds the root's
later waves").

The tool reads every YAML file under bootstrap/ and, for each folder, the root
Application that syncs it (the Application whose source path is that folder). It
prints every Application with its `argocd.argoproj.io/sync-wave` (0 when unset) and
whether `syncPolicy.automated` is set, then reports each manual Application whose wave
is below the highest wave of any object its root syncs.

With --base REF, it reports only the Applications in files changed since REF
(`git diff --name-only REF...HEAD`), as on a pull request. With --github, each report
is also a GitHub Actions warning annotation, and the report goes to the job summary
($GITHUB_STEP_SUMMARY) when that is set.

Exit codes: 0 when nothing is reported, or with --warn-only; 1 when a manual
Application is below its root's highest wave; 2 on a usage error or a file that cannot
be read (an unreadable YAML file or a sync wave that is not an integer).

Usage: tools/check_manual_app_waves.py [--repo-root DIR] [--base REF] [--github]
                                       [--warn-only]
"""
import argparse
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

BOOTSTRAP = 'bootstrap'
WAVE = 'argocd.argoproj.io/sync-wave'


@dataclass(frozen=True)
class Resource:
    """One object in a bootstrap folder."""
    file: str
    kind: str
    name: str
    wave: int
    automated: bool
    paths: tuple


def wave_of(doc, file):
    """The object's sync wave as an integer; 0 when the annotation is unset."""
    annotations = (doc.get('metadata') or {}).get('annotations') or {}
    value = annotations.get(WAVE, '0')
    try:
        return int(str(value).strip())
    except ValueError:
        raise ValueError(f'{file}: sync wave {value!r} is not an integer') from None


def source_paths(spec):
    """The repository paths an Application's source or sources point at."""
    sources = list(spec.get('sources') or [])
    if spec.get('source'):
        sources.append(spec['source'])
    return tuple(s['path'].strip('/') for s in sources if isinstance(s, dict) and s.get('path'))


def read_resources(repo_root):
    """Every object in the YAML files under bootstrap/, grouped by folder (relative path)."""
    folders = {}
    for path in sorted((repo_root / BOOTSTRAP).rglob('*.y*ml')):
        rel = path.relative_to(repo_root).as_posix()
        try:
            docs = list(yaml.safe_load_all(path.read_text()))
        except yaml.YAMLError as error:
            raise ValueError(f'{rel}: {error}') from None
        folder = path.parent.relative_to(repo_root).as_posix()
        for doc in docs:
            if not isinstance(doc, dict) or 'kind' not in doc:
                continue
            spec = doc.get('spec') or {}
            is_app = doc['kind'] == 'Application'
            folders.setdefault(folder, []).append(Resource(
                file=rel,
                kind=doc['kind'],
                name=(doc.get('metadata') or {}).get('name', ''),
                wave=wave_of(doc, rel),
                automated=is_app and (spec.get('syncPolicy') or {}).get('automated') is not None,
                paths=source_paths(spec) if is_app else (),
            ))
    return folders


def root_name(folder, folders):
    """The name of the Application under bootstrap/ that syncs the folder, or the folder."""
    for resources in folders.values():
        for res in resources:
            if res.kind == 'Application' and folder in res.paths:
                return res.name
    return folder


def check(folders, changed=None):
    """(table rows, findings). A finding is a manual Application below its root's highest wave.

    Each row is (root, name, wave, automated, file). When `changed` is a set of file
    paths, findings are limited to Applications in those files.
    """
    rows, findings = [], []
    for folder, resources in sorted(folders.items()):
        root = root_name(folder, folders)
        highest = max(res.wave for res in resources)
        for res in resources:
            if res.kind != 'Application':
                continue
            rows.append((root, res.name, res.wave, res.automated, res.file))
            if res.name == root or res.automated or res.wave >= highest:
                continue
            if changed is not None and res.file not in changed:
                continue
            findings.append((root, res.name, res.wave, highest, res.file))
    rows.sort(key=lambda row: (row[0], row[2], row[1]))
    return rows, findings


def changed_files(base, repo_root):
    """The files changed between REF and HEAD, as repository-relative paths."""
    out = subprocess.run(['git', 'diff', '--name-only', f'{base}...HEAD'], cwd=repo_root,
                         capture_output=True, text=True, check=True).stdout
    return set(out.split())


def message(finding):
    root, name, wave, highest, _ = finding
    return (f'{name}: manual sync at wave {wave}, below the highest wave {highest} of root '
            f'{root}; once merged, sync it by hand or check that Argo CD shows it Healthy '
            f'(argocd app get {name}), or every later wave waits on it')


def summary(rows, findings):
    """The report as Markdown, for the GitHub Actions job summary."""
    lines = ['## Manual Applications below the highest sync wave', '']
    if findings:
        lines += ['After the merge, sync each of these by hand or check that it is Healthy:', '']
        lines += [f'- `{f[1]}` ({f[4]}): wave {f[2]}, root `{f[0]}` highest wave {f[3]}'
                  for f in findings]
    else:
        lines.append('None.')
    lines += ['', '| Root | Application | Wave | Automated |', '| --- | --- | --- | --- |']
    lines += [f'| {r[0]} | {r[1]} | {r[2]} | {"yes" if r[3] else "no"} |' for r in rows]
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--repo-root', type=Path, default=Path.cwd(),
                        help='the repository to read (default: the current folder)')
    parser.add_argument('--base', help='report only Applications in files changed since REF')
    parser.add_argument('--github', action='store_true',
                        help='also write GitHub Actions warnings and the job summary')
    parser.add_argument('--warn-only', action='store_true',
                        help='exit 0 even when a manual Application is reported')
    args = parser.parse_args(argv)
    try:
        folders = read_resources(args.repo_root)
        changed = changed_files(args.base, args.repo_root) if args.base else None
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        detail = error.stderr if isinstance(error, subprocess.CalledProcessError) else error
        print(f'error: {detail}', file=sys.stderr)
        return 2
    rows, findings = check(folders, changed)
    print(f'{"ROOT":<12} {"APPLICATION":<28} {"WAVE":>5}  AUTOMATED')
    for root, name, wave, automated, _ in rows:
        print(f'{root:<12} {name:<28} {wave:>5}  {"yes" if automated else "no"}')
    for finding in findings:
        print(f'warning: {message(finding)}', file=sys.stderr)
        if args.github:
            print(f'::warning file={finding[4]},title=Manual Application below the highest '
                  f'wave::{message(finding)}')
    if not findings:
        print('no manual Applications below their root\'s highest wave'
              + (' in the changed files' if changed is not None else ''))
    step_summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if args.github and step_summary:
        with open(step_summary, 'a') as out:
            out.write(summary(rows, findings))
    return 1 if findings and not args.warn_only else 0


if __name__ == '__main__':
    sys.exit(main())
