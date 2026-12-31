#!/usr/bin/env python3
"""Install the coord skill for every project of this user. Standard library only.

  python install.py              Claude Code and Codex
  python install.py claude       only Claude Code   (~/.claude/skills/coord)
  python install.py codex        only Codex         (~/.agents/skills/coord)
  python install.py --uninstall  remove it (add claude or codex to pick one)

Nothing is deleted: a different or removed copy is moved to skill-backups, next to the skills folder.
"""
import argparse, filecmp, os, pathlib, shutil, sys, time

NAME = 'coord'
SOURCE = pathlib.Path(__file__).resolve().parent / 'skills' / NAME
HOME = pathlib.Path.home()
CLAUDE = pathlib.Path(os.environ.get('CLAUDE_CONFIG_DIR') or HOME / '.claude')
CODEX = pathlib.Path(os.environ.get('CODEX_HOME') or HOME / '.codex')
TARGETS = {'claude': ('Claude Code', CLAUDE / 'skills' / NAME, '/coord help'),
           'codex': ('Codex', HOME / '.agents' / 'skills' / NAME, '$coord help')}


def files(folder):
    return {p.relative_to(folder) for p in folder.rglob('*') if p.is_file() and '__pycache__' not in p.parts}


def same(a, b):
    return files(a) == files(b) and all(filecmp.cmp(a / f, b / f, shallow=False) for f in files(a))


def set_aside(target):
    """Outside the skills folder, or the old copy would load as a second skill."""
    base = target.parent.parent / 'skill-backups' / f'{NAME}-{time.strftime("%Y%m%d-%H%M%S")}'
    spot, n = base, 1
    while spot.exists(): n += 1; spot = base.with_name(f'{base.name}-{n}')
    spot.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(target), str(spot))
    return spot


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('tool', nargs='?', choices=[*TARGETS, 'all'], default='all')
    p.add_argument('--uninstall', action='store_true')
    a = p.parse_args()
    failed = False
    for key, (label, target, hello) in TARGETS.items():
        if a.tool not in (key, 'all'): continue
        if target.is_symlink() or (target.exists() and target.resolve() != target.parent.resolve() / NAME):
            print(f'{label}: {target} is a link made by something else; left alone'); failed = True; continue
        if a.uninstall:
            print(f'{label}: removed, copy kept in {set_aside(target)}' if target.exists() else f'{label}: not installed'); continue
        if target.exists() and same(SOURCE, target):
            print(f'{label}: already up to date in {target}'); continue
        old = set_aside(target) if target.exists() else None
        shutil.copytree(SOURCE, target, ignore=shutil.ignore_patterns('__pycache__'))
        print(f'{label}: installed in {target}' + (f'\n  previous copy moved to {old}' if old else '') + f'\n  open a new chat and type {hello}')
    legacy = CODEX / 'skills' / NAME
    if a.tool in ('codex', 'all') and legacy.exists():
        print(f'Note: Codex also reads {legacy}, so the skill would appear twice. Remove that copy if you do not need it.')
    sys.exit(failed)


if __name__ == '__main__':
    main()
