"""Support for /coord. Standard library only; the only command that writes in the project is claim, and only the unit's mark in the plan.

  python plans.py help                    the commands of /coord
  python plans.py list                    plans with open work in the repo and its worktrees
  python plans.py list <plan>             that plan, item by item
  python plans.py clash <plan> u3 [u4 ...]       started units of any plan, and uncommitted changes, that touch what these units touch
  python plans.py claim <plan> u3 [u4 ...]       same check, and marks [~] the units that nothing blocks; exit 1 when one was not marked
  python plans.py run "command" [--tail 5]       full output goes to a temp file; prints exit code, grouped errors and the end
  python plans.py cost [session-id]       list-price cost of a session and its agents (default: this session; Codex: tokens)
  python plans.py cost --days 7 [--project text]   sessions that used /coord against those that did not (Claude Code only)
"""
import argparse, collections, contextlib, functools, glob, hashlib, json, os, pathlib, re, shutil, subprocess, sys, tempfile, time, types

sys.stdout.reconfigure(encoding='utf-8')
BOX = re.compile(r'(?m)^\s*(?:[-*+]|\d+[.)]|\|)?\s*(U\d+\s*)?\[([ xX~!])\]\s*(.*)$')
NAME = re.compile(r'(todo|plan|plano|roadmap|tasks?|tarefas?|backlog)', re.I)
HOME = re.compile(r'(^|/)(plans|planos|tasks|checkpoints)/[^/]+\.md$', re.I)
OLD = re.compile(r'(^|/)(archive|arquivo|node_modules|third_party|vendor)/', re.I)
NEXT = re.compile(r'(?mi)^#+\s*(?:pr[óo]xim|next)[^\n]*\n+([^\n#]+)')
# US$ per million: input, output, cache write 1h, cache write 5m, cache read (platform.claude.com pricing, 2026-12-31)
# first match wins; an id without a minor version (opus-5) is the older, dearer model
PRICE = [(re.compile(k), v) for k, v in (
    (r'fable-5(?!-\d\b)', (10, 50, 20, 12.5, 1)), (r'fable', (8, 40, 16, 10, .2)),
    (r'opus-(4|5(?!-\d\b))', (5, 25, 10, 6.25, .5)), (r'opus', (4, 20, 8, 5, .2)),
    (r'sonnet-4', (3, 15, 6, 3.75, .3)), (r'sonnet-5(?!-\d\b)', (2, 10, 4, 2.5, .2)), (r'sonnet', (2, 10, 4, 2.5, .1)),
    (r'haiku-4', (1, 5, 2, 1.25, .1)), (r'haiku', (.1, .5, .2, .125, .01)))]


def price(model, size):
    p = next((v for k, v in PRICE if k.search(model)), None)
    if 'fable-5-1' in model: p = (10, 50, 20, 12.5, .25)
    return tuple(x * 5 for x in p) if p and 'haiku' in model and 'haiku-4' not in model and size > 100_000 else p
LOGS = pathlib.Path(os.environ.get('CLAUDE_CONFIG_DIR') or pathlib.Path.home() / '.claude') / 'projects'
CODEX = pathlib.Path(os.environ.get('CODEX_HOME') or pathlib.Path.home() / '.codex')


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
/coord add <plan> <request>    fit something new into the plan, without running it
/coord fix <plan> u3 <problem> reopen one unit that came out wrong and fix only that
/coord cost                    what this chat used, agents included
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
    return re.sub('\r\n?', '\n', read(p).decode('utf-8-sig', 'replace'))


def boxes(s):
    return [(m.lower(), (u.strip() + ' ' + x).strip()) for u, m, x in BOX.findall(s)]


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


def scan(folder, everything=False):
    """One row per plan, for people to read. Conflicts are looked for in every copy: see gather()."""
    top = git(folder, 'rev-parse', '--show-toplevel').strip(); found = collections.defaultdict(dict)
    for n, t, s in copies(folder):
        if s is None or not everything and not has_work(n, s): continue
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
    for l in (pathlib.Path(t) / n).read_text(encoding='utf-8-sig', errors='replace').splitlines():
        if l.startswith('#'): head = l.lstrip('# ').strip(); continue
        m = BOX.match(l); stop = re.match(r'\W*(stop|pare|parar)\b', l, re.I)
        if not (m or stop) or shown >= 80: continue
        if head: print(f'\n{head}'); head = None
        shown += 1; print(f'  [{m[2].lower()}] ' + ' '.join(((m[1] or '').strip() + ' ' + m[3]).split(' | ')[0].split())[:120] if m else '  -- ' + l.strip('* ')[:120])
    if not b and nx: print(f'\nnext: {nx[1].strip()[:200]}')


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


def field(text, name):
    """The value of `| name: ...` in a unit line; None when the unit does not declare it."""
    m = re.search(r'\|\s*' + name + r'\s*:([^|]*)', text, re.I)
    return None if not m else [x for x in (re.sub(r'\([^()]*\)(?=\s|$)|`', '', p).strip() for p in re.split(r'[,;](?![^{}]*\})', m[1])) if x and x.lower() not in ('none', '-')]


def paths(text, tree):
    """The unit's files, relative to the tree and in lower case (Windows and macOS ignore case)."""
    raw = field(text, 'files?')
    if raw is None: return None
    out = []
    for p in raw:
        for q in [p] if ' ' not in p or (tree / p).exists() else p.split():
            q = q.replace('\\', '/').lower(); root = tree.as_posix().lower() + '/'
            out.append(re.sub(r'^(\./)+', '', q[len(root):] if q.startswith(root) else q).strip('/') or '.')
    return out


def overlap(a, b):
    """Same path, one inside the other, or a pattern (* ? {a,b}) that may reach the other. [x] is literal: some frameworks use it in names."""
    inside = lambda x, y: y == '.' or x == y or x.startswith(y + '/')
    base = lambda p: '/'.join(p.split('/')[:next(i for i, s in enumerate(p.split('/')) if re.search(r'[*?{]', s))]) or '.'
    wild = [bool(re.search(r'[*?{]', p)) for p in (a, b)]
    if not any(wild): return inside(a, b) or inside(b, a)
    if all(wild): return inside(base(a), base(b)) or inside(base(b), base(a))
    glob_, p = (a, b) if wild[0] else (b, a)
    turn = {'**/': '(?:.*/)?', '**': '.*', '*': '[^/]*', '?': '[^/]', '{': '(?:', '}': ')', ',': '|'}
    rx = ''.join(turn.get(t) or re.escape(t) for t in re.findall(r'\*\*/|\*\*|.', glob_))
    try: return inside(base(glob_), p) or bool(re.fullmatch(rx + '(?:/.*)?', p))
    except re.error: return True


STAMP = re.compile(r'\(base\s+([^,()]*?)\s*,\s*(\d{4}-\d\d-\d\d[T ]+\d\d:\d\d(?::\d\d)?)\s*\)', re.I)


def uid(x):
    return (re.match(r'\W*(U\d+)\b', x, re.I) or ['', ''])[1].upper()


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


def reservations(plans, here):
    """Every [~] in every copy: (key, tree it is attributed to, its line there, the line in each copy, trees).

    Git copies a committed mark into other worktrees: that is still one reservation. It belongs to the tree where the
    mark is not committed (it was made there, Git did not bring it), then to the worktree named after the plan,
    then to the first tree (main folder). Copies may list different files: all of them count."""
    found = collections.defaultdict(list)
    for n, t, b in plans:
        for m, x in b:
            if m == '~': found[same_mark(n, x)].append((t, x))
    committed = functools.lru_cache(None)(lambda t, n: {same_mark(n, x) for m, x in boxes(git(t, 'show', f'HEAD:{n}').lstrip('\ufeff')) if m == '~'})
    out = []
    for k, same in found.items():
        def rank(i):
            t = same[i][0]; made = k not in committed(t, k[0])
            return made, t.name.lower() == plan_id(k[0]), made and t == here, -i
        t, x = same[max(range(len(same)), key=rank) if len(same) > 1 else 0]
        out.append((k, t, x, [y for _, y in same], [u for u, _ in same]))
    return out


def gather(folder, want, finished=False):
    """Everything a check needs, read now: all copies of all plans, their reservations and the uncommitted files."""
    top = git(folder, 'rev-parse', '--show-toplevel').strip(); here = pathlib.Path(top or folder).resolve()
    every = [(n, t.resolve(), s) for n, t, s in copies(folder)]; names = dict.fromkeys(n for n, _, s in every if s is not None and has_work(n, s))
    rows = [(None, n) for n in names]; hit = match(rows, want) or (match([(None, n) for n in dict.fromkeys(n for n, _, _ in every)], want) if finished else [])
    if len(hit) != 1: raise SystemExit(f'{len(hit) or "no"} plans with open work match "{want}": ' + ', '.join(r[1] for r in (hit or rows)[:12]))
    n = hit[0][1]
    if not any(m == n and t == here for m, t, _ in every) and (here / n).is_file(): every.append((n, here, read_plan(here / n)))  # ignored by Git here
    plans = [(m, t, boxes(s)) for m, t, s in every if s is not None]
    dirty = []; parts = iter(git(here, 'status', '--porcelain', '-z', '-uall').split('\0') if top else [])
    for p in parts:
        if p: dirty.append(p[3:])
        if p[:1] in ('R', 'C'): dirty.append(next(parts))
    return types.SimpleNamespace(here=here, n=n, plans=plans, mine=next((b for m, t, b in plans if m == n and t == here), None), taken=reservations(plans, here),
                                 dirty=dirty, unreadable=[(t / m).as_posix() for m, t, s in every if s is None])


def judge(g, i, mark, text):
    """What stands in the way of unit i, one line each."""
    n, here = g.n, g.here; files = paths(text, here); found = []; norm = lambda xs: {re.sub(r'\W+', ' ', x.lower()).strip(): x for x in xs or []}
    if files is None: found.append('  no "files:" in this unit: cannot compare it')
    found += [f'  UNKNOWN cannot read {p}' for p in g.unreadable]
    closed = lambda name, unit: [(m, t) for p, t, b in g.plans if p == name for m, x in b if unit and uid(x) == unit and m in 'x!']
    say = lambda marks: ', '.join(f'[{m}] in {t.as_posix()}' for m, t in marks)
    apart = [(m, t) for m, t in closed(n, i) if t != here]
    if apart and mark in ' ~': found.append(f'  copies of the plan differ on {i}: ' + say([(mark, here)] + apart))
    for k, t, x, lines, trees in g.taken:
        if mark == '~' and k == same_mark(n, text): continue  # this very mark, or a copy of it
        known = [p for p in (paths(y, t) for y in lines) if p is not None]; other = [p for ps in known for p in ps]
        both = sorted({p for p in other for q in files or [] if overlap(p, q)})
        u1, u2 = norm(field(text, 'uses')), norm([u for y in lines for u in field(y, 'uses') or []]); shared = [u1[w] for w in u1 if w in u2]
        who = brief(k[0], x); turn = 'your mark is first' if mark == '~' and order(n, text, here) < order(k[0], x, t) else 'their mark is first'
        note = '' if t == here else f'  [other worktree: {t.as_posix()}]' + ('  [the same mark is also in this folder]' if here in trees else '')
        done = closed(k[0], k[1]); note += f'  [copies of the plan differ: {say([("~", t)] + done)}]' if done else ''
        if k[:2] == (n, i): found.append(f'  BUSY same unit: {who}  [{turn}]{note}'); continue
        if shared: found.append(f'  BUSY uses {", ".join(shared)}: {who}  [{turn}]{note}')
        if both: found.append(f'  BUSY files {", ".join(both[:6])}: {who}  [{turn}]{note}' if t == here else f'  MERGE files {", ".join(both[:6])}: {who}{note}')
        if not known and t == here: found.append(f'  UNKNOWN started without "files:": {who}{note}')
    changed = [p for p in g.dirty if p != n and any(overlap(p.lower(), q) for q in files or [])]
    if changed: found.append(f'  CHANGED not committed: {", ".join(changed[:8])}' + (f' and {len(changed) - 8} more' if len(changed) > 8 else ''))
    return found


def clash(folder, want, ids):
    g = gather(folder, want); b = g.mine
    if b is None: b = next(r[0][3] for r in scan(folder) if r[1] == g.n)
    for i in dict.fromkeys(x.upper() for x in ids):
        mark, text = next(((m, x) for m, x in b if uid(x) == i), (None, None))
        if not mark: raise SystemExit(f'{i} is not in {g.n}')
        found = ([] if mark == '~' else ['  not marked [~] yet: other chats cannot see it. Mark it, then check again']) + judge(g, i, mark, text)
        print(f'{i}: ' + ('look' if found else 'clear')); print(*found, sep='\n', end='\n' if found else '')


@contextlib.contextmanager
def lock(folder, wait=30):
    """One claim at a time per repository, all worktrees included. The system frees the lock when its process dies, so none is ever
    stale; the file stays, since deleting it could let two in. It is in the temp folder because a sandbox may make .git read-only."""
    top = git(folder, 'rev-parse', '--show-toplevel').strip(); at = pathlib.Path(top or folder).resolve()
    if top: at = (at / git(at, 'rev-parse', '--git-common-dir').strip()).resolve()
    f = pathlib.Path(tempfile.gettempdir()) / f'coord_{hashlib.md5(os.path.normcase(at).encode("utf-8", "replace")).hexdigest()[:16]}.lock'
    try: o = open(f, 'a+b')
    except OSError as e: raise SystemExit(f'nothing marked: cannot open the lock file ({e})')
    with o:
        end = time.monotonic() + wait
        while True:
            try:
                if os.name == 'nt': import msvcrt; o.seek(0); msvcrt.locking(o.fileno(), msvcrt.LK_NBLCK, 1)
                else: import fcntl; fcntl.flock(o, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > end: raise SystemExit(f'nothing marked: another claim has held {f.as_posix()} for {wait} s. Try again')
                time.sleep(.05)
        try: yield
        finally:
            if os.name == 'nt': o.seek(0); msvcrt.locking(o.fileno(), msvcrt.LK_UNLCK, 1)


def put_mark(path, i, text, stamp):
    """Turn the [ ] of unit i into [~] with its stamp; every other byte stays. Raises OSError, with the plan untouched, when it cannot."""
    path = path.resolve(); old = read(path); parts = re.split(rb'(\r\n|\r|\n)', old); moved = OSError('the plan changed during the check; run it again')
    for k in range(0, len(parts), 2):
        s = parts[k].decode('utf-8', 'surrogateescape'); bom = '\ufeff' if k == 0 and s.startswith('\ufeff') else ''; s = s[len(bom):]; m = BOX.match(s)
        if m and uid(((m[1] or '').strip() + ' ' + m[3]).strip()) == i: break
    else: raise moved
    if boxes(s.encode('utf-8', 'surrogateescape').decode('utf-8', 'replace')) != [(' ', text)]: raise moved
    head = '' if m[1] else re.match(r'\W*U\d+\b[*_`]*', m[3], re.I)[0]; rest = re.sub(r'^\s*\(base\s[^()]*\)', '', m[3][len(head):])  # a released unit may keep its old stamp
    gap = '' if not head and s[:m.start(3)].endswith((' ', '\t')) else ' '
    s = s[:m.start(2)] + '~' + s[m.end(2):m.start(3)] + head + gap + stamp + (rest if rest[:1] in ('', ' ', '\t', ':', '.', ',') else ' ' + rest)
    parts[k] = (bom + s).encode('utf-8', 'surrogateescape'); tmp = path.with_name(f'.{path.name}.{os.getpid()}.{time.time_ns()}.tmp')
    try:
        with open(tmp, 'xb') as o: o.write(b''.join(parts)); o.flush(); os.fsync(o.fileno())
        if os.name != 'nt': shutil.copymode(path, tmp)
        for left in range(39, -1, -1):
            if read(path) != old: raise moved
            try: os.replace(tmp, path); break
            except PermissionError:  # Windows: someone has the plan open for an instant
                if not left: raise
                time.sleep(.05)
    finally:
        with contextlib.suppress(FileNotFoundError): tmp.unlink()
    return boxes(s.encode('utf-8', 'surrogateescape').decode('utf-8', 'replace'))[0][1]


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
                found = judge(g, i, mark, text); why = 'something blocks it' if any(re.match(r'  (BUSY|UNKNOWN|no "files:")', l) for l in found) else ''
                if not why:
                    stamp = f'(base {git(g.here, "rev-parse", "--short", "HEAD").strip() or "none"}, {time.strftime("%Y-%m-%d %H:%M:%S")})'
                    try: new = put_mark(plan, i, text, stamp); g.taken.append((same_mark(g.n, new), g.here, new, [new], [g.here]))
                    except OSError as e: why = f'could not write the plan: {e}'
            (left if why else done).append(i)
            print(f'{i}: {"look" if found or why else "clear"}, ' + (f'not marked, {why}' if why else f'marked [~] {stamp}')); print(*found, sep='\n', end='\n' if found else '')
    print(f'marked in {plan.as_posix()}: {", ".join(done) or "none"}' + (f'; not marked: {", ".join(left)}' if left else '')); return 1 if left else 0


ERR = re.compile(r'\b(error|erro|fail(ed|ure|ures)?|falhou|falha|exception|traceback|fatal|assert\w*|panic|warning)\b', re.I)
BASH = next((b for b in (r'C:\Program Files\Git\bin\bash.exe', '/bin/bash') if os.path.exists(b)), None)


def run(cmd, tail):
    """Noise stays on disk, signal comes back: nothing is lost, the file has every line."""
    t = time.time(); f = pathlib.Path(tempfile.gettempdir()) / 'coord' / f'{time.strftime("%m%d_%H%M%S")}_{os.getpid()}.log'; f.parent.mkdir(exist_ok=True)
    with open(f, 'wb') as o: code = subprocess.run([BASH, '-c', cmd] if BASH else cmd, shell=not BASH, stdout=o, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL).returncode
    ls = [re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', l).rstrip() for l in f.read_text(encoding='utf-8', errors='replace').splitlines()]; cut = lambda l: l if len(l) < 240 else l[:240] + '...'
    print(f'exit {code}, {time.time() - t:.0f} s, {len(ls)} lines, full output: {f.as_posix()}')
    if len(ls) <= 25: print('\n'.join(map(cut, ls))); return code
    same = collections.OrderedDict()
    for i, l in enumerate(ls[:-tail]):
        if ERR.search(l): same.setdefault(re.sub(r'\d+', '#', l.strip()), []).append((i + 1, l.strip()))
    for v in list(same.values())[:12]: print(f'  line {v[0][0]}' + (f' (x{len(v)})' if len(v) > 1 else '') + f': {cut(v[0][1])}')
    if len(same) > 12: print(f'  ... {len(same) - 12} other kinds in the file')
    print('  end:'); print('\n'.join('  ' + cut(l) for l in [l for l in ls if l.strip()][-tail:])); return code


def measure(main):
    """One session with its agents. A message is written several times in the log; only its largest usage counts."""
    out = dict(usd=collections.Counter(), calls=collections.Counter(), agents=0, peak=0, agent_peak=0, compact=0, coord=False, kinds=collections.Counter())
    main = pathlib.Path(main); subs = glob.glob(str(main.with_suffix('')) + '/subagents/**/*.jsonl', recursive=True)
    for f in [main, *map(pathlib.Path, subs)]:
        who = 'main' if f == main else 'agents'; use = {}; out['agents'] += who == 'agents'; cuts = set()
        for l in open(f, 'rb'):
            if who == 'main' and b'<command-name>/coord' in l and b'"type":"user"' in l: out['coord'] = True
            if b'"usage"' not in l and b'compact_boundary' not in l: continue
            try: j = json.loads(l)
            except ValueError: continue
            if j.get('subtype') == 'compact_boundary': cuts.add(j.get('uuid')); continue
            m = j.get('message') or {}; u = m.get('usage')
            if j.get('type') != 'assistant' or not u or (who == 'main' and j.get('isSidechain')): continue
            if (u.get('output_tokens') or 0) >= (use.get(m['id'], (0, {}))[1].get('output_tokens') or 0): use[m['id']] = (m.get('model') or '', u)
        out['compact'] += len(cuts)
        for model, u in use.values():
            g = lambda k: u.get(k) or 0; size = g('input_tokens') + g('cache_creation_input_tokens') + g('cache_read_input_tokens'); p = price(model, size)
            if not p: continue
            w5 = (u.get('cache_creation') or {}).get('ephemeral_5m_input_tokens') or 0; w = g('cache_creation_input_tokens')
            v = dict(input=g('input_tokens') * p[0], output=g('output_tokens') * p[1], write=(w - w5) * p[2] + w5 * p[3], read=g('cache_read_input_tokens') * p[4])
            for k, x in v.items(): out['kinds'][k] += x / 1e6
            out['usd'][who] += sum(v.values()) / 1e6; out['calls'][who] += 1
            key = 'peak' if who == 'main' else 'agent_peak'; out[key] = max(out[key], size)
    return out


def line(m):
    t = sum(m['usd'].values()) or 1e-9
    return (f"US$ {t:.2f} list price (main {m['usd']['main']:.2f}, agents {m['usd']['agents']:.2f}); {m['agents']} agents; calls {m['calls']['main']}+{m['calls']['agents']}; "
            f"peak main {m['peak'] / 1e3:.0f}k, agent {m['agent_peak'] / 1e3:.0f}k; compactions {m['compact']}; " + ', '.join(f'{k} {v / t:.0%}' for k, v in m['kinds'].most_common()))


def codex(sid):
    """A Codex chat with its agents, in tokens: every rollout names the root chat, and its counter is cumulative."""
    metas = {}
    for f in [*CODEX.glob('sessions/**/rollout-*.jsonl'), *CODEX.glob('archived_sessions/rollout-*.jsonl')]:
        try:
            with open(f, encoding='utf-8', errors='replace') as o: p = json.loads(o.readline()).get('payload') or {}
        except (OSError, ValueError): continue
        if p.get('id'): metas[p['id']] = (p.get('session_id') or p['id'], f)
    root = next((r for i, (r, _) in metas.items() if i.startswith(sid)), None)
    if not root: return None
    out = []
    for i, (r, f) in metas.items():
        if r != root: continue
        best = {}
        for l in open(f, encoding='utf-8', errors='replace'):
            if '"token_count"' not in l: continue
            try: u = ((json.loads(l).get('payload') or {}).get('info') or {}).get('total_token_usage') or {}
            except ValueError: continue
            if u.get('total_tokens', 0) >= best.get('total_tokens', 0): best = u
        out.append((i == root, best))
    k = lambda who, key: sum(u.get(key) or 0 for m, u in out if m in who)
    both = (True, False); inp, hit = k(both, 'input_tokens'), k(both, 'cached_input_tokens')
    return (f"{k(both, 'total_tokens'):,} tokens (main {k((True,), 'total_tokens'):,}, agents {k((False,), 'total_tokens'):,}); {sum(not m for m, _ in out)} agents; "
            f"input {inp:,} of which {hit:,} cached ({hit / (inp or 1):.0%}); output {k(both, 'output_tokens'):,}. Tokens only: no price is computed for Codex")


def cost(a):
    if not a.days:
        here = os.environ.get('CODEX_THREAD_ID'); c = codex(a.what or here) if here else None
        if c: print(c); return
        sid = a.what or os.environ.get('CLAUDE_CODE_SESSION_ID') or ''; fs = list(LOGS.glob(f'*/{sid}*.jsonl')) if sid else []
        if not fs and a.what and not here: c = codex(a.what)
        if c: print(c); return
        if not fs: raise SystemExit('session not found; pass its id')
        print(line(measure(max(fs, key=lambda f: f.stat().st_size)))); return
    groups = {True: [], False: []}
    for f in LOGS.glob('*/*.jsonl'):
        if f.stat().st_mtime < time.time() - a.days * 86400 or a.project.lower() not in f.parent.name.lower(): continue
        m = measure(f)
        if m['calls']['main'] > 5: groups[m['coord']].append((f, m))
    for k, name in ((True, 'with /coord'), (False, 'without')):
        g = groups[k]; n = sum(sum(m['calls'].values()) for _, m in g); t = sum(sum(m['usd'].values()) for _, m in g)
        print(f'{name}: {len(g)} sessions, US$ {t:.2f}, {n} calls' + (f', US$ {t / n:.4f} per call, US$ {t / len(g):.2f} per session, {sum(m["compact"] for _, m in g)} compactions' if n else ''))
    for f, m in sorted(groups[True], key=lambda x: -sum(x[1]['usd'].values()))[:12]: print(f'  {f.parent.name[-28:]}/{f.stem[:8]}: {line(m)}')
    print('Compare cost per closed unit of similar work (plan log), not cost per call: cheaper calls can still mean more calls.')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); p.add_argument('cmd', choices=['help', 'list', 'clash', 'claim', 'run', 'cost']); p.add_argument('what', nargs='?'); p.add_argument('units', nargs='*'); p.add_argument('--days', type=float); p.add_argument('--project', default=''); p.add_argument('--tail', type=int, default=5)
    a = p.parse_args()
    if a.cmd == 'run' and not a.units: sys.exit(run(a.what or '', a.tail))
    if a.cmd in ('clash', 'claim'):
        if not a.what or not a.units: p.error(f'{a.cmd} needs a plan and at least one unit')
        sys.exit((clash if a.cmd == 'clash' else claim)('.', a.what, a.units))
    if a.units: p.error('unexpected: ' + ' '.join(a.units) + ' (put the command in quotes)')
    print(HELP) if a.cmd == 'help' else cost(a) if a.cmd == 'cost' else show('.', a.what) if a.what else pending('.')
