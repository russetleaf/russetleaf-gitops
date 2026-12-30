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

The tool reads every YAML file under bootstrap/. A root is an Application there whose
source (or one of whose sources) has a path under bootstrap/; it syncs the YAML files
of that folder, and of its subfolders when the source sets `directory.recurse`, less
those its `directory.exclude` globs leave out and those its `directory.include` globs
do not name. For each root, the tool takes the highest wave of every object it syncs
(itself included), prints every Application it syncs with its
`argocd.argoproj.io/sync-wave` (0 when unset) and whether `syncPolicy.automated` is
set (an empty or null `automated`, or `automated.enabled: false`, counts as manual),
and reports each manual Application whose wave is below that highest wave.

The tool reads plain YAML only, so it fails (exit 2) rather than guess on the cases
it does not model: a root's folder that holds a kustomization.yaml or a Chart.yaml, a
source with Kustomize, Helm, plugin or Jsonnet options, a `directory.include` or
`exclude` glob with braces, a root's path that does not exist, a YAML file under
bootstrap/ that no root syncs, and a file that more than one root syncs.

With --base REF, it reports only the Applications in files changed since REF
(`git diff --name-only REF...HEAD`), as on a pull request. With --github, each report
is also a GitHub Actions warning annotation, and the report goes to the job summary
($GITHUB_STEP_SUMMARY) when that is set.

Exit codes: 0 when nothing is reported, or with --warn-only; 1 when a manual
Application is below its root's highest wave; 2 on a usage error or a file that cannot
be read (an unreadable YAML file or a sync wave that is not an integer), or a layout
the tool does not model (above).

Usage: tools/check_manual_app_waves.py [--repo-root DIR] [--base REF] [--github]
                                       [--warn-only]
"""
import argparse
import fnmatch
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import yaml

BOOTSTRAP = 'bootstrap'
WAVE = 'argocd.argoproj.io/sync-wave'


@dataclass(frozen=True)
class Source:
    """One source of an Application that points at a path in this repository."""
    path: str
    recurse: bool
    include: str
    exclude: str
    options: tuple


@dataclass(frozen=True)
class Resource:
    """One object in a YAML file under bootstrap/."""
    file: str
    kind: str
    name: str
    wave: int
    automated: bool
    sources: tuple


SOURCE_OPTIONS = ('kustomize', 'helm', 'plugin')
TOOL_FILES = ('kustomization.yaml', 'kustomization.yml', 'Kustomization', 'Chart.yaml')


def wave_of(doc, file):
    """The object's sync wave as an integer; 0 when the annotation is unset."""
    annotations = (doc.get('metadata') or {}).get('annotations') or {}
    value = annotations.get(WAVE, '0')
    try:
        return int(str(value).strip())
    except ValueError:
        raise ValueError(f'{file}: sync wave {value!r} is not an integer') from None


def is_automated(spec):
    """Whether syncPolicy.automated is set and not turned off with `enabled: false`."""
    automated = (spec.get('syncPolicy') or {}).get('automated')
    if automated is None:
        return False
    return not (isinstance(automated, dict) and automated.get('enabled') is False)


def app_sources(spec):
    """The Application's sources that have a repository path."""
    sources = list(spec.get('sources') or [])
    if spec.get('source'):
        sources.append(spec['source'])
    found = []
    for src in sources:
        if not isinstance(src, dict) or not src.get('path'):
            continue
        directory = src.get('directory') or {}
        options = tuple(key for key in SOURCE_OPTIONS if src.get(key))
        if directory.get('jsonnet'):
            options += ('directory.jsonnet',)
        found.append(Source(path=str(src['path']).strip('/'),
                            recurse=bool(directory.get('recurse')),
                            include=str(directory.get('include') or ''),
                            exclude=str(directory.get('exclude') or ''),
                            options=options))
    return tuple(found)


def source_paths(spec):
    """The repository paths an Application's source or sources point at."""
    return tuple(src.path for src in app_sources(spec))


def read_resources(repo_root):
    """Every object in the YAML files under bootstrap/, grouped by folder (relative path)."""
    folders = {}
    for path in sorted((repo_root / BOOTSTRAP).rglob('*')):
        rel = path.relative_to(repo_root).as_posix()
        if path.name in TOOL_FILES:
            raise ValueError(f'{rel}: Argo CD renders this folder with Kustomize or Helm, '
                             'which this tool does not model')
        if not path.is_file() or path.suffix not in ('.yaml', '.yml'):
            continue
        try:
            docs = list(yaml.safe_load_all(path.read_text()))
        except yaml.YAMLError as error:
            raise ValueError(f'{rel}: {error}') from None
        folder = path.parent.relative_to(repo_root).as_posix()
        folders.setdefault(folder, [])
        for doc in docs:
            if not isinstance(doc, dict) or 'kind' not in doc:
                continue
            spec = doc.get('spec') or {}
            is_app = doc['kind'] == 'Application'
            folders[folder].append(Resource(
                file=rel,
                kind=doc['kind'],
                name=(doc.get('metadata') or {}).get('name', ''),
                wave=wave_of(doc, rel),
                automated=is_app and is_automated(spec),
                sources=app_sources(spec) if is_app else (),
            ))
    return folders


def globs(value, root):
    """A directory include or exclude value as a list of globs; braces are refused."""
    if not value:
        return []
    if '{' in value:
        raise ValueError(f'root {root}: directory glob {value!r} uses braces, which this '
                         'tool does not model')
    return [value]


def matches(rel, patterns):
    """Whether a file path relative to the source path matches any glob."""
    return any(fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(PurePosixPath(rel).name, pat)
               for pat in patterns)


def synced_files(root, src, files, folders):
    """The bootstrap files that one source of a root syncs."""
    if src.path not in folders and not any(f.startswith(src.path + '/') for f in folders):
        raise ValueError(f'root {root}: source path {src.path} has no YAML files')
    if src.options:
        raise ValueError(f'root {root}: source {src.path} sets {", ".join(src.options)}, '
                         'which this tool does not model')
    include, exclude = globs(src.include, root), globs(src.exclude, root)
    chosen = set()
    for file in files:
        folder = file.rsplit('/', 1)[0]
        if folder != src.path and not (src.recurse and folder.startswith(src.path + '/')):
            continue
        rel = file[len(src.path) + 1:]
        if include and not matches(rel, include):
            continue
        if exclude and matches(rel, exclude):
            continue
        chosen.add(file)
    return chosen


def roots_of(folders):
    """{root Resource: set of files it syncs}, failing on files with no root or two roots."""
    files = sorted({res.file for resources in folders.values() for res in resources})
    roots = {}
    for resources in folders.values():
        for res in resources:
            if res.kind != 'Application':
                continue
            mine = [s for s in res.sources if s.path == BOOTSTRAP
                    or s.path.startswith(BOOTSTRAP + '/')]
            if mine:
                roots[res] = set().union(*(synced_files(res.name, s, files, folders)
                                           for s in mine))
    owner = {}
    for root, synced in roots.items():
        for file in synced:
            if file in owner:
                raise ValueError(f'{file} is synced by more than one root: {owner[file]} and '
                                 f'{root.name}')
            owner[file] = root.name
    orphans = [f for f in files if f not in owner]
    if orphans:
        raise ValueError(f'no root Application syncs {", ".join(orphans)}')
    return roots


def check(folders, changed=None):
    """(table rows, findings). A finding is a manual Application below its root's highest wave.

    Each row is (root, name, wave, automated, file). When `changed` is a set of file
    paths, findings are limited to Applications in those files. Raises ValueError on
    a layout the tool does not model.
    """
    by_file = {}
    for resources in folders.values():
        for res in resources:
            by_file.setdefault(res.file, []).append(res)
    rows, findings = [], []
    for root, synced in sorted(roots_of(folders).items(), key=lambda item: item[0].name):
        members = [res for file in sorted(synced) for res in by_file.get(file, [])]
        if not members:
            continue
        highest = max(res.wave for res in members)
        for res in members:
            if res.kind != 'Application':
                continue
            rows.append((root.name, res.name, res.wave, res.automated, res.file))
            if res is root or res.automated or res.wave >= highest:
                continue
            if changed is not None and res.file not in changed:
                continue
            findings.append((root.name, res.name, res.wave, highest, res.file))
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
        rows, findings = check(folders, changed)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        detail = error.stderr if isinstance(error, subprocess.CalledProcessError) else error
        print(f'error: {detail}', file=sys.stderr)
        return 2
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
