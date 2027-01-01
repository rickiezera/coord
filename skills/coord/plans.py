"""Support for /coord. Standard library only; the commands that write in the project are claim (the unit's mark in the plan) and verify (the
unit's evidence line in the plan; the command it runs does whatever it does).

  python plans.py help                    the commands of /coord
  python plans.py list                    plans with open work in the repo and its worktrees
  python plans.py list <plan>             that plan, item by item
  python plans.py check <plan>            errors and warnings in the plan, with line numbers; writes nothing, exit 1 only with errors
  python plans.py ready [plan] [--json]   what can start now, what can run together, and why each other unit cannot start; writes nothing
  python plans.py doctor [plan] [--json]  what is inconsistent: errors, copies that differ, [~] units, stale plans; writes nothing, exit 1 only with errors
  python plans.py clash <plan> u3 [u4 ...]       started units of any plan, and uncommitted changes, that touch what these units touch
  python plans.py claim <plan> u3 [u4 ...]       same check, and marks [~] the units that nothing blocks; exit 1 when one was not marked
  python plans.py verify <plan> u3 [--cmd "command"] [--tail 5]   runs the test and records the result under the unit; exit code of the command
  python plans.py evidence [plan] [u3 ...] [--json]   per unit: valid, stale, failed or none; writes nothing
  python plans.py run "command" [--tail 5] [--rtk]   full output goes to a temp file; prints exit code, grouped errors and the end. On Windows
                                          it uses Git Bash when installed, else cmd. --rtk: through RTK, only if asked for
  python plans.py logs [last|name|path] ["text"] [--regex] [--context 2] [--max 20] [--lines 10-40]   list, search or read those files
  python plans.py cost [session-id] [--plan text] [--json]   tokens used by a session and its agents (default: this session), per unit
  python plans.py cost --days 7 [--project text]   sessions that used /coord against those that did not (Claude Code only)
"""
import argparse, collections, contextlib, functools, hashlib, os, pathlib, re, shutil, subprocess, sys, tempfile, time, types

sys.dont_write_bytecode = True  # the installer compares folders, so no __pycache__ in the installed one
HERE = os.path.dirname(os.path.realpath(__file__))
if sys.path[:1] != [HERE]: sys.path.insert(0, HERE)  # these modules, never a logs.py or usage.py of the user's project
import doctor, evidence, logs, parse, usage
from parse import BOX, NEXT, STAMP, STOP, boxes, decode, field, overlap, paths, uid

sys.stdout.reconfigure(encoding='utf-8')
NAME = re.compile(r'(todo|plan|plano|roadmap|tasks?|tarefas?|backlog)', re.I)
HOME = re.compile(r'(^|/)(plans|planos|tasks|checkpoints)/[^/]+\.md$', re.I)
OLD = re.compile(r'(^|/)(archive|arquivo|node_modules|third_party|vendor)/', re.I)


def git(d, *a):
    try: r = subprocess.run(['git', '-C', str(d), *a], capture_output=True, text=True, encoding='utf-8', errors='replace')
    except FileNotFoundError: return ''
    return r.stdout if r.returncode == 0 else ''


HELP = '''/coord plan <request>          write the plan to a file and say how to run it; does not start the work
/coord run <plan>              run the first pending session, one fresh agent per unit, then stop
/coord run <plan> u1           run only unit 1 (u2-u4: a range)
/coord run <plan> s1           run the whole of session (phase) 1
/coord run <plan> all          run everything, still stopping at each approval point
/coord list                    plans with pending work
/coord list <plan>             the plan item by item, with what is already done
/coord ready <plan>            what can start now, and why the rest has to wait
/coord doctor <plan>           what is inconsistent in the plan, and how to fix it
/coord add <plan> <request>    fit something new into the plan, without running it
/coord fix <plan> u3 <problem> reopen one unit that came out wrong and fix only that
/coord cost                    tokens this chat used, agents included
/coord help                    this list

In Codex, type $coord instead of /coord.
To resume after running out of quota, a crash or a closed chat: repeat the same run command.
Without <plan>: the one in use in this chat, or the only pending one in the folder. Part of the name is enough.
[ ] to do   [~] started, not closed   [x] done   [!] blocked'''


def read(p):
    """The bytes of a plan. Windows denies access for an instant while another process replaces the file."""
    for i in range(40):
        try: return p.read_bytes()
        except PermissionError:
            if i == 39 or not p.is_file(): raise
            time.sleep(.05)


def read_plan(p):
    return decode(read(p))


def has_work(n, s):
    return any(m != 'x' for m, _ in boxes(s)) or bool(HOME.search(n) and NEXT.search(s))


def plan_id(n):
    return n.rsplit('/', 1)[-1][:-3].lower().replace('_todo', '')


def copies(folder):
    """Every copy of every plan, in all worktrees: (name, tree, text). The text is None when the file exists but cannot be read."""
    top = git(folder, 'rev-parse', '--show-toplevel').strip()
    trees = [l[9:] for l in git(folder, 'worktree', 'list', '--porcelain').splitlines() if l.startswith('worktree ')] if top else [folder]
    for t in map(pathlib.Path, trees):
        if not t.is_dir(): continue
        names = git(t, 'ls-files', '-co', '-z', '--exclude-standard', '*.md').split('\0') if top else [p.relative_to(t).as_posix() for p in t.rglob('*.md')]
        for n in sorted(set(names)):
            if not n or OLD.search(n) or not (HOME.search(n) or NAME.search(n.rsplit('/', 1)[-1])): continue
            try: yield n, t, read_plan(t / n)
            except PermissionError:
                if (t / n).is_file(): yield n, t, None
            except OSError: continue


def scan(folder, everything=False, only=None):
    """One row per plan (of those in `only`, when given), for people to read. Conflicts are looked for in every copy: see gather()."""
    top = git(folder, 'rev-parse', '--show-toplevel').strip(); found = collections.defaultdict(dict)
    for n, t, s in copies(folder):
        if s is None or only is not None and n not in only or not everything and not has_work(n, s): continue
        b = boxes(s); c = collections.Counter(m for m, _ in b); nx = NEXT.search(s)
        when = top and git(t, 'log', '-1', '--format=%ct', '--', n).strip(); dirty = top and git(t, 'status', '--porcelain', '--', n).strip()
        found[n].setdefault(hashlib.md5(s.encode()).hexdigest(), []).append((int((t / n).stat().st_mtime) if dirty or not when else int(when), t.as_posix(), c, b, nx))
    rows = []
    for n, versions in found.items():
        stem = plan_id(n)
        # owner: the worktree named after the plan, then the newest text; equal copies fall to the first tree (main folder)
        best = max((v for vs in versions.values() for v in vs[:1] + [x for x in vs[1:] if x[1].rsplit('/', 1)[-1].lower() == stem]), key=lambda v: (v[1].rsplit('/', 1)[-1].lower() == stem, v[0])); rows.append((best, n, len(versions)))
    return sorted(rows, key=lambda r: -r[0][0])


def match(rows, want):
    key = lambda x: re.sub(r'[^a-z0-9]+', '_', x.lower().replace('\\', '/').removesuffix('.md')).strip('_'); q = key(want)
    return [r for r in rows if key(r[1]) == q or key(pathlib.Path(r[1]).stem) == q] or [r for r in rows if q in key(pathlib.Path(r[1]).stem)]


def show(folder, want):
    rows = scan(folder, True); hit = match(rows, want)
    if len(hit) != 1: print(f'{len(hit) or "no"} plans match "{want}": ' + ', '.join(r[1] for r in (hit or rows)[:12])); return
    (when, t, c, b, nx), n, k = hit[0]; print(f'{t}/{n}\n{c["x"]} done, {c["~"]} started, {c["!"]} blocked, {c[" "]} open'); head = None; shown = 0
    s = read_plan(pathlib.Path(t) / n); skip = parse.skipped(s)
    for i, l in enumerate(s.split('\n'), 1):
        if i in skip: continue
        if l.startswith('#'): head = l.lstrip('# ').strip(); continue
        m = BOX.match(l); stop = STOP.match(l)
        if not (m or stop) or shown >= 80: continue
        if head: print(f'\n{head}'); head = None
        shown += 1; print(f'  [{m[2].lower()}] ' + ' '.join(((m[1] or '').strip() + ' ' + m[3]).split(' | ')[0].split())[:120] if m else '  -- ' + l.strip('* ')[:120])
    if not b and nx: print(f'\nnext: {nx[1].strip()[:200]}')


def check(folder, want):
    """The copy of the current folder, which is the one claim marks, or else the one that list shows. Exit code 2: there is no such plan."""
    top = git(folder, 'rev-parse', '--show-toplevel').strip(); here = pathlib.Path(top or folder).resolve(); f = pathlib.Path(folder) / want
    if not f.is_file():
        rows = [(None, n) for n in dict.fromkeys(n for n, _, _ in copies(folder))]; hit = match(rows, want)
        if len(hit) != 1: print(f'{len(hit) or "no"} plans match "{want}": ' + ', '.join(r[1] for r in (hit or rows)[:12])); return 2
        n = hit[0][1]; f = here / n
        if not f.is_file(): here = pathlib.Path(next(r[0][1] for r in scan(folder, True) if r[1] == n)); f = here / n
    plan = parse.parse(read_plan(f)); found = parse.problems(plan, here); errors = sum(kind == 'error' for _, kind, _ in found); print(f.resolve().as_posix())
    for line, kind, x in found: print(f'line {line}: {kind}: {x}')
    count = lambda n, what: f'{n} {what}' + 's' * (n != 1)
    print(f'{count(len(plan.units), "unit")}, {count(errors, "error")}, {count(len(found) - errors, "warning")}'); return 1 if errors else 0


def pending(folder):
    rows = scan(folder)
    for (when, t, c, b, nx), n, k in rows[:15]:
        print(f'{t}/{n}  ({time.strftime("%Y-%m-%d %H:%M", time.localtime(when))})' + (f'  [{k} versions across worktrees; owner or newest shown]' if k > 1 else ''))
        if b: print(f'   open {c[" "]}, interrupted {c["~"]}, blocked {c["!"]}, done {c["x"]}')
        for mark, label, top_n in (('~', 'interrupted', 3), (' ', 'next', 1)):
            for m, x in [y for y in b if y[0] == mark][:top_n]: print(f'   {label}: {x[:130]}')
        if nx and not c[' ']: print(f'   next: {nx[1].strip()[:150]}')
    if not rows: print('no plan with open work found')
    elif len(rows) > 15: print(f'... {len(rows) - 15} older plans not shown')


def brief(n, x):
    return f'{n} {" ".join(x.split(" | ")[0].split())[:110]}'


def order(n, x, t):
    """The earlier mark goes first; every chat sorts by the same key, so two of them never both think they are first."""
    when = (re.search(r'\d{4}-\d\d-\d\d[T ]+\d\d:\d\d(?::\d\d)?', x) or [''])[0]
    return ' '.join(when.replace('T', ' ').split()), n, int((re.search(r'\d+', uid(x)) or ['0'])[0]), t.as_posix()


def same_mark(n, x):
    """What identifies a reservation: plan, unit, base and time; without a base and time, the whole line."""
    m = STAMP.search(x); line = ' '.join(x.split())
    return n, uid(x) or line, (m[1].lower(), ' '.join(m[2].replace('T', ' ').split())) if m else line


def last_commit(tree, names):
    """(name, text) of these files as last committed in the tree, with one call to Git; those not in the commit are left out."""
    names = [n for n in names if '\n' not in n]
    try: out = subprocess.run(['git', '-C', str(tree), 'cat-file', '--batch'], input=''.join(f'HEAD:{n}\n' for n in names).encode(), capture_output=True).stdout
    except FileNotFoundError: return
    at = 0
    for n in names:
        end = out.find(b'\n', at); head = out[at:end].split(b' ')
        if end < 0: return
        at = end + 1
        if len(head) == 3 and head[1] == b'blob' and head[2].isdigit(): size = int(head[2]); yield n, decode(out[at:at + size]); at += size + 1


def reservations(plans, here):
    """Every [~] in every copy: (key, tree it is attributed to, its line there, the line in each copy, trees).

    Git copies a committed mark into other worktrees: that is still one reservation. It belongs to the tree where the
    mark is not committed (it was made there, Git did not bring it), then to the worktree named after the plan,
    then to the first tree (main folder). Copies may list different files: all of them count."""
    found = collections.defaultdict(list)
    for n, t, b in plans:
        for m, x in b:
            if m == '~': found[same_mark(n, x)].append((t, x))
    wanted = collections.defaultdict(set)
    for k, same in found.items():
        for t, _ in same if len(same) > 1 else (): wanted[t].add(k[0])
    committed = functools.lru_cache(None)(lambda t: {same_mark(n, x) for n, s in last_commit(t, sorted(wanted[t])) for m, x in boxes(s) if m == '~'})
    out = []
    for k, same in found.items():
        def rank(i):
            t = same[i][0]; made = k not in committed(t)
            return made, t.name.lower() == plan_id(k[0]), made and t == here, -i
        t, x = same[max(range(len(same)), key=rank) if len(same) > 1 else 0]
        out.append((k, t, x, [y for _, y in same], [u for u, _ in same]))
    return out


def snapshot(folder):
    """(is it a Git repository, root of the current tree, every copy of every plan as (name, tree, text or None))."""
    top = git(folder, 'rev-parse', '--show-toplevel').strip(); return bool(top), pathlib.Path(top or folder).resolve(), [(n, t.resolve(), s) for n, t, s in copies(folder)]


def changes(tree):
    """Files of the tree with changes that are not committed."""
    dirty = []; parts = iter(git(tree, 'status', '--porcelain', '-z', '-uall').split('\0'))
    for p in parts:
        if p: dirty.append(p[3:])
        if p[:1] in ('R', 'C'): dirty.append(next(parts))
    return dirty


def gather(folder, want, finished=False):
    """Everything a check needs, read now: all copies of all plans, their reservations and the uncommitted files."""
    top, here, every = snapshot(folder); names = dict.fromkeys(n for n, _, s in every if s is not None and has_work(n, s))
    rows = [(None, n) for n in names]; hit = match(rows, want) or (match([(None, n) for n in dict.fromkeys(n for n, _, _ in every)], want) if finished else [])
    if len(hit) != 1: raise SystemExit(f'{len(hit) or "no"} plans with open work match "{want}": ' + ', '.join(r[1] for r in (hit or rows)[:12]))
    n = hit[0][1]
    if not any(m == n and t == here for m, t, _ in every) and (here / n).is_file(): every.append((n, here, read_plan(here / n)))  # ignored by Git here
    return context(top, here, every, n)


def context(top, here, every, n):
    """What conflicts() compares the units of plan n with, seen from the tree `here`."""
    plans = [(m, t, boxes(s)) for m, t, s in every if s is not None]
    return types.SimpleNamespace(here=here, n=n, plans=plans, mine=next((b for m, t, b in plans if m == n and t == here), None), taken=reservations(plans, here),
                                 dirty=changes(here) if top else [], unreadable=[(t / m).as_posix() for m, t, s in every if s is None])


STOPS = ('busy', 'unknown', 'no_files')  # the kinds of conflict that keep a unit from being marked


def conflicts(g, i, mark, text):
    """What touches unit i, as dicts: kind (see STOPS; differ, merge and changed are only for people to know), text (what clash and
    claim print), share (the files or resources), and plan, unit, since, tree of the other unit when there is one."""
    n, here = g.n, g.here; files = paths(text, here); found = []; norm = parse.resources
    def add(kind, line, share=(), k=None, x='', t=None):
        stamp = STAMP.search(x); found.append(dict(kind=kind, text=line, share=list(share), plan=k and k[0], unit=k and uid(x), since=stamp and stamp[2], tree=t and t.as_posix()))
    if files is None: add('no_files', 'no "files:" in this unit: cannot compare it')
    for p in g.unreadable: add('unknown', f'UNKNOWN cannot read {p}', [p])
    closed = lambda name, unit: [(m, t) for p, t, b in g.plans if p == name for m, x in b if unit and uid(x) == unit and m in 'x!']
    say = lambda marks: ', '.join(f'[{m}] in {t.as_posix()}' for m, t in marks)
    apart = [(m, t) for m, t in closed(n, i) if t != here]
    if apart and mark in ' ~': add('differ', f'copies of the plan differ on {i}: ' + say([(mark, here)] + apart))
    for k, t, x, lines, trees in g.taken:
        if mark == '~' and k == same_mark(n, text): continue  # this very mark, or a copy of it
        known = [p for p in (paths(y, t) for y in lines) if p is not None]; other = [p for ps in known for p in ps]
        both = sorted({p for p in other for q in files or [] if overlap(p, q)})
        u1, u2 = norm(field(text, 'uses')), norm([u for y in lines for u in field(y, 'uses') or []]); shared = [u1[w] for w in u1 if w in u2]
        who = brief(k[0], x); turn = 'your mark is first' if mark == '~' and order(n, text, here) < order(k[0], x, t) else 'their mark is first'
        note = '' if t == here else f'  [other worktree: {t.as_posix()}]' + ('  [the same mark is also in this folder]' if here in trees else '')
        done = closed(k[0], k[1]); note += f'  [copies of the plan differ: {say([("~", t)] + done)}]' if done else ''
        if k[:2] == (n, i): add('busy', f'BUSY same unit: {who}  [{turn}]{note}', (), k, x, t); continue
        if shared: add('busy', f'BUSY uses {", ".join(shared)}: {who}  [{turn}]{note}', shared, k, x, t)
        if both and t == here: add('busy', f'BUSY files {", ".join(both[:6])}: {who}  [{turn}]{note}', both, k, x, t)
        elif both: add('merge', f'MERGE files {", ".join(both[:6])}: {who}{note}', both, k, x, t)
        if not known and t == here: add('unknown', f'UNKNOWN started without "files:": {who}{note}', (), k, x, t)
    changed = [p for p in g.dirty if p != n and any(overlap(p.lower(), q) for q in files or [])]
    if changed: add('changed', f'CHANGED not committed: {", ".join(changed[:8])}' + (f' and {len(changed) - 8} more' if len(changed) > 8 else ''), changed)
    return found


def judge(g, i, mark, text):
    """What stands in the way of unit i, one line each."""
    return ['  ' + c['text'] for c in conflicts(g, i, mark, text)]


def clash(folder, want, ids):
    g = gather(folder, want); b = g.mine
    if b is None: b = next(r[0][3] for r in scan(folder) if r[1] == g.n)
    for i in dict.fromkeys(x.upper() for x in ids):
        mark, text = next(((m, x) for m, x in b if uid(x) == i), (None, None))
        if not mark: raise SystemExit(f'{i} is not in {g.n}')
        found = ([] if mark == '~' else ['  not marked [~] yet: other chats cannot see it. Mark it, then check again']) + judge(g, i, mark, text)
        print(f'{i}: ' + ('look' if found else 'clear')); print(*found, sep='\n', end='\n' if found else '')


@contextlib.contextmanager
def lock(folder, wait=30, undone='nothing marked'):
    """One claim at a time per repository, all worktrees included. The system frees the lock when its process dies, so none is ever
    stale; the file stays, since deleting it could let two in. It is in the temp folder because a sandbox may make .git read-only."""
    top = git(folder, 'rev-parse', '--show-toplevel').strip(); at = pathlib.Path(top or folder).resolve()
    if top: at = (at / git(at, 'rev-parse', '--git-common-dir').strip()).resolve()
    f = pathlib.Path(tempfile.gettempdir()) / f'coord_{hashlib.md5(os.path.normcase(at).encode("utf-8", "replace")).hexdigest()[:16]}.lock'
    try: o = open(f, 'a+b')
    except OSError as e: raise SystemExit(f'{undone}: cannot open the lock file ({e})')
    with o:
        end = time.monotonic() + wait
        while True:
            try:
                if os.name == 'nt': import msvcrt; o.seek(0); msvcrt.locking(o.fileno(), msvcrt.LK_NBLCK, 1)
                else: import fcntl; fcntl.flock(o, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > end: raise SystemExit(f'{undone}: another chat has held {f.as_posix()} for {wait} s. Try again')
                time.sleep(.05)
        try: yield
        finally:
            if os.name == 'nt': o.seek(0); msvcrt.locking(o.fileno(), msvcrt.LK_UNLCK, 1)


MOVED = 'the plan changed during the check; run it again'


def put_mark(path, i, text, stamp):
    """Turn the [ ] of unit i into [~] with its stamp; every other byte stays. Raises OSError, with the plan untouched, when it cannot."""
    path = path.resolve(); old = read(path); parts = re.split(rb'(\r\n|\r|\n)', old); skip = parse.skipped(decode(old)); moved = OSError(MOVED)
    for k in range(0, len(parts), 2):
        if k // 2 + 1 in skip: continue
        s = parts[k].decode('utf-8', 'surrogateescape'); bom = '\ufeff' if k == 0 and s.startswith('\ufeff') else ''; s = s[len(bom):]; m = BOX.match(s)
        if m and uid(((m[1] or '').strip() + ' ' + m[3]).strip()) == i: break
    else: raise moved
    if boxes(s.encode('utf-8', 'surrogateescape').decode('utf-8', 'replace')) != [(' ', text)]: raise moved
    head = '' if m[1] else re.match(r'\W*U\d+\b[*_`]*', m[3], re.I)[0]; rest = re.sub(r'^\s*\(base\s[^()]*\)', '', m[3][len(head):])  # a released unit may keep its old stamp
    gap = '' if not head and s[:m.start(3)].endswith((' ', '\t')) else ' '
    s = s[:m.start(2)] + '~' + s[m.end(2):m.start(3)] + head + gap + stamp + (rest if rest[:1] in ('', ' ', '\t', ':', '.', ',') else ' ' + rest)
    parts[k] = (bom + s).encode('utf-8', 'surrogateescape'); replace(path, old, b''.join(parts))
    return boxes(s.encode('utf-8', 'surrogateescape').decode('utf-8', 'replace'))[0][1]


def replace(path, old, new):
    """Swap the content of the (resolved) plan in one step. Raises OSError, with the plan untouched, when it is no longer `old`."""
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{time.time_ns()}.tmp')
    try:
        with open(tmp, 'xb') as o: o.write(new); o.flush(); os.fsync(o.fileno())
        if os.name != 'nt': shutil.copymode(path, tmp)
        for left in range(39, -1, -1):
            if read(path) != old: raise OSError(MOVED)
            try: os.replace(tmp, path); break
            except PermissionError:  # Windows: someone has the plan open for an instant
                if not left: raise
                time.sleep(.05)
    finally:
        with contextlib.suppress(FileNotFoundError): tmp.unlink()


def claim(folder, want, ids):
    """Check and mark as one step: no other claim can read the plans between the two. Returns the exit code."""
    done, left = [], []
    with lock(folder):
        g = gather(folder, want, finished=True); plan = g.here / g.n
        if g.mine is None: raise SystemExit(f'nothing marked: {g.n} has no readable copy in {g.here.as_posix()}; it is in ' + ', '.join(t.as_posix() for m, t, _ in g.plans if m == g.n))
        for i in dict.fromkeys(x.upper() for x in ids):
            mark, text = next(((m, x) for m, x in g.mine if uid(x) == i), (None, '')); found = []
            if mark is None: why = f'{i} is not in {g.n}'
            elif mark == '~': why = f'already started: {brief(g.n, text)}. Another chat may be on it, or it was interrupted: the user decides. To release it, put it back to [ ]'
            elif mark != ' ': why = ('already done' if mark == 'x' else 'blocked') + f' [{mark}]: {brief(g.n, text)}. To redo it, put it back to [ ]'
            else:
                met = conflicts(g, i, mark, text); found = ['  ' + c['text'] for c in met]; why = 'something blocks it' if any(c['kind'] in STOPS for c in met) else ''
                if not why:
                    stamp = f'(base {git(g.here, "rev-parse", "--short", "HEAD").strip() or "none"}, {time.strftime("%Y-%m-%d %H:%M:%S")})'
                    try: new = put_mark(plan, i, text, stamp); g.taken.append((same_mark(g.n, new), g.here, new, [new], [g.here]))
                    except OSError as e: why = f'could not write the plan: {e}'
            (left if why else done).append(i)
            print(f'{i}: {"look" if found or why else "clear"}, ' + (f'not marked, {why}' if why else f'marked [~] {stamp}')); print(*found, sep='\n', end='\n' if found else '')
    print(f'marked in {plan.as_posix()}: {", ".join(done) or "none"}' + (f'; not marked: {", ".join(left)}' if left else '')); return 1 if left else 0


# Command contract: each module has commands(sub), which adds its argparse subparsers with set_defaults(go=function);
# go(args) returns the exit code (None is 0). Every long option takes a value: main() relies on it to accept one before the command.
def commands(sub):
    sub.add_parser('help').set_defaults(go=lambda a: print(HELP))
    sub.choices['help'].add_argument('what', nargs='?')
    c = sub.add_parser('list'); c.add_argument('what', nargs='?'); c.set_defaults(go=lambda a: show('.', a.what) if a.what else pending('.'))
    c = sub.add_parser('check'); c.add_argument('what'); c.set_defaults(go=lambda a: check('.', a.what))
    for name, f in (('clash', clash), ('claim', claim)):
        c = sub.add_parser(name); c.add_argument('what', nargs='?'); c.add_argument('units', nargs='*')
        c.set_defaults(go=lambda a, c=c, f=f: f('.', a.what, a.units) if a.what and a.units else c.error(f'{a.cmd} needs a plan and at least one unit'))


def main(argv):
    style = dict(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p = argparse.ArgumentParser(**style); sub = p.add_subparsers(dest='cmd', required=True, parser_class=functools.partial(argparse.ArgumentParser, **style))
    for register in (commands, doctor.commands, evidence.commands, logs.commands, usage.commands): register(sub)
    i = 0  # options written before the command move to just after it, where its subparser reads them
    while i < len(argv) and argv[i].startswith('--') and argv[i] != '--' and not '--help'.startswith(argv[i]): i += 1 if '=' in argv[i] else 2
    if 0 < i < len(argv): argv = [argv[i], *argv[:i], *argv[i + 1:]]
    a, extra = p.parse_known_args(argv)
    if extra: p.error('unexpected: ' + ' '.join(extra) + ' (put the command in quotes)')
    return a.go(a)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
