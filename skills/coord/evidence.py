"""verify: run the test of a unit and record the result under it in the plan. evidence: whether that record still holds.

The record is one line under the unit, replaced by the next run:
  - evidence: pass | exit 0 | rev 1a2b3c4+changes | files 9f8e7d6c5b4a | deps U1=aa11bb | 2027-01-01 02:10:00 | python -m unittest tests/test_x.py
rev: the commit then ('none' without one), '+changes' when the unit's files were not all committed. files: hash of the contents of
the files that the unit's `files:` matches ('changed-during-run' when they changed while the command ran: it proves nothing).
deps: the same for each unit it comes `after`, directly or not (left out without one). The command is last, so it may hold `|`;
as a JSON string when it starts with a quote or has control characters; secrets that can be recognized are written as ***.

The hash takes tracked and untracked files that Git does not ignore (all files without Git), and any file named in `files:` itself.
CRLF and LF are the same. The plan and __pycache__ never count. Committing changes nothing.
Limit: only the unit's own files are watched, not what they depend on (libraries, configuration, the environment). A change in the
files of a unit it comes after is reported as a note, "a dependency changed", and does not make the evidence stale.

evidence --json: {format: 1, command, plan, tree, units: [{id, line, state, status, why, changed, notes, record}]}
  status  valid, stale, failed or none; why: '' when valid or none
  changed files that differ from the recorded commit, when Git can tell (stale only), else null; notes: [text]
  record  null or {result, exit, rev, files, deps: {id: hash}, time, cmd}
When it cannot answer (exit 2): {format, command, error, plans: [candidates]}.
"""
import concurrent.futures, hashlib, json, os, pathlib, re, subprocess, sys, time

import doctor, logs, parse, plans

FORMAT = 1
UNSETTLED = 'changed-during-run'
LINE = re.compile(r'\s*[-*+] evidence: (pass|fail) \| exit (-?\d+) \| rev (\S+) \| files (\S+)(?: \| deps (\S+))? \| (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \| (.*?)\s*$')
MARKER = re.compile(r'(\s*)((?:[-*+]|\d+[.)])\s+)?')
SKIP = ('.git', '.hg', '.svn', '__pycache__')
LONGEST = 400

NAMES = r'(?:token|secret|passw(?:or)?d|passwd|pwd|api[_-]?key|access[_-]?key|private[_-]?key|credential|auth(?!or))'
VALUE = r'''(?!\*\*\*|[$%-])(?:\\?"[^"]*"|'[^']*'|[^\s"';&|<>]+)'''  # a reference such as $TOKEN is not the secret
SECRETS = [re.compile(x, re.I) for x in (
    r'(authorization\s*[:=]\s*(?:(?:bearer|basic|token)\s+)?)' + r'(?!\*\*\*|[$%]|bearer\b|basic\b|token\b)[^\s"\';&|<>]+',
    r'(\bbearer\s+)(?!\*\*\*|[$%])[\w.~+/=-]{8,}',
    r'((?<!\S)--?[\w-]*' + NAMES + r'[\w-]*(?:\s*=\s*|\s+))' + VALUE,
    r'((?<![\w-])[\w.]*' + NAMES + r'[\w.]*["\']?\s*=(?!=)\s*)' + VALUE,
    r'(://[^\s/:@"\']+:)(?!\*\*\*|[$%])[^\s/@"\']+(?=@)',
    r'((?<!\S)(?:-u|--user)\s+["\']?[^\s:"\']+:)(?!\*\*\*|[$%])[^\s"\']+')]

PROGRAMS = set('python python3 py pytest tox uv ruff mypy npm npx pnpm yarn node deno bun tsc jest vitest make cmake ctest cargo go dotnet mvn gradle ./gradlew bash sh pwsh flutter dart swift rake bundle mix composer phpunit'.split())
WORDS = set('test tests run build check lint unittest pytest discover vet fmt verify all ci typecheck clippy exec'.split())


def mask(cmd):
    for rx in SECRETS: cmd = rx.sub(r'\1***', cmd)
    return cmd


def encode(cmd):
    cmd = mask(cmd)
    if len(cmd) > LONGEST: cmd = cmd[:LONGEST] + ' ...'
    return json.dumps(cmd) if cmd != cmd.strip() or cmd.startswith('"') or not cmd.isprintable() else cmd


def decode(text):
    if not text.startswith('"'): return text
    try: v = json.loads(text)
    except ValueError: return text
    return v if isinstance(v, str) else text


def command_of(check):
    """The command that `check:` is, or None when it is prose (or may be): prose never reaches a shell."""
    text = (check or '').strip()
    m = re.fullmatch(r'`([^`]+)`\.?', text)
    if m: return m[1].strip() or None
    if not text.isascii() or not text.isprintable() or re.search(r'[`;,()<>|&]', text): return None
    t = text.split()
    if not t or t[0] not in PROGRAMS or len(t) == 1 and t[0] not in ('pytest', 'tox', 'make', 'jest', 'vitest', 'tsc', 'ctest', 'phpunit'): return None
    plain = lambda x, before: x in WORDS or x.startswith('-') or before.startswith('-') or before == 'run' or bool(re.search(r'[./\\=:_*\d]', x))
    return text if all(plain(x, b) and not re.search(r'[^./]\.$|:$', x) for b, x in zip(t, t[1:])) else None


def recorded(u):
    """The record of the unit, the newest when a merge left two, or None."""
    found = []
    for _, l in u.below:
        m = LINE.match(l)
        if m: found.append(dict(result=m[1], exit=int(m[2]), rev=m[3], files=m[4], deps=dict(x.split('=', 1) for x in (m[5] or '').split(',') if '=' in x), time=m[6], cmd=decode(m[7])))
    return max(found, key=lambda r: r['time'], default=None)


# ---- files

class Tree:
    """The files of one folder, listed once."""
    def __init__(self, root, git=True):
        self.root = pathlib.Path(root); self.names = self.listed(self.root) if git else None; self.git = self.names is not None; self.hashes = {}

    @staticmethod
    def listed(folder, *how):
        try: r = subprocess.run(['git', '-C', str(folder), 'ls-files', *(how or ('-co',)), '-z', '--exclude-standard'], capture_output=True)
        except OSError: return None
        return [os.fsdecode(x) for x in r.stdout.split(b'\0') if x] if r.returncode == 0 else None

    def walk(self, start, name):
        for folder, dirs, files in os.walk(start):
            links = [d for d in dirs if os.path.islink(os.path.join(folder, d))]; dirs[:] = [d for d in dirs if d not in SKIP and d not in links]
            rel = os.path.relpath(folder, start).replace(os.sep, '/')
            for f in files + links: yield '/'.join(x for x in (name, '' if rel == '.' else rel, f) if x and x != '.')

    def match(self, patterns, plan):
        """Names, relative to the tree, of the files that exist now and that the patterns reach; never the plan."""
        tests = []
        for p in patterns:
            low = p.lower()
            if re.search(r'[*?{]', p):
                try: tests.append((low, parse.pattern(low).fullmatch))
                except re.error: tests.append((low, lambda n: True))
            else: tests.append((low, lambda n, low=low: low == '.' or n == low or n.startswith(low + '/')))
        wanted = lambda n: any(t(n.lower()) for _, t in tests)
        out = set()

        def add(names, prefix=''):
            for n in names:
                n = prefix + n.rstrip('/'); low = n.lower(); hit = wanted(n)
                if not hit and not any(q.startswith(low + '/') for q, _ in tests): continue
                if os.path.isdir(self.root / n) and not os.path.islink(self.root / n):  # a submodule or a repository inside
                    add(self.listed(self.root / n) or (), n + '/')
                elif hit: out.add(n)

        if self.git: add(self.names)
        for p in patterns:
            if re.search(r'[*?{]', p):
                if self.git: continue
                parts = p.split('/'); base = '/'.join(parts[:next(i for i, s in enumerate(parts) if re.search(r'[*?{]', s))])
                out.update(n for n in self.walk(self.root / base, base) if wanted(n))
                continue
            full = self.root / p; outside = os.path.isabs(p) or p == '..' or p.startswith('../')
            if os.path.isdir(full):
                if not self.git or outside: out.update(self.walk(full, p))
            elif os.path.isfile(full) and p.lower() not in {n.lower() for n in out}: out.add(p)  # named: counts even if ignored
        skip = plan.lower(); own = re.compile(r'(^|/)\.' + re.escape(skip.rsplit('/', 1)[-1]) + r'\.\d+\.\d+\.tmp$')
        return sorted(n for n in out if n.lower() != skip and not own.search(n.lower()) and not n.endswith('.pyc') and '__pycache__' not in n.split('/')
                      and (os.path.isfile(self.root / n) or os.path.islink(self.root / n)))

    def content(self, name):
        if name not in self.hashes:
            f = self.root / name
            try:
                data = os.readlink(f).replace('\\', '/').encode('utf-8', 'surrogateescape') if os.path.islink(f) else f.read_bytes()
                if b'\0' not in data[:8000]: data = data.replace(b'\r\n', b'\n')
                self.hashes[name] = hashlib.sha256(data).hexdigest()
            except OSError: self.hashes[name] = 'unreadable'
        return self.hashes[name]

    def state(self, names):
        """{name: hash of its content}."""
        with concurrent.futures.ThreadPoolExecutor(8) as pool: return dict(zip(names, pool.map(self.content, names)))


def total(state, size=12):
    return hashlib.sha256(''.join(f'{n}\0{h}\n' for n, h in sorted(state.items())).encode('utf-8', 'surrogateescape')).hexdigest()[:size]


def declared(u, tree):
    return parse.paths(u.text, tree.root, fold=False) or []


def dependencies(tree, plan, units, u, own):
    """{id: hash of the files of each unit u comes after}, without the files u has itself."""
    out = {}
    for i in sorted(parse.reach(units).get(u.id, ()), key=lambda i: units[i].line):
        files = declared(units[i], tree) if i != u.id else []
        if files: out[i] = total(tree.state([n for n in tree.match(files, plan) if n not in own]), 6)
    return out


def differing(tree, rev, files, plan):
    """Files of the unit that differ from the commit, new ones included; None when Git cannot tell."""
    if not tree.git or rev == 'none': return None
    try: r = subprocess.run(['git', '-C', str(tree.root), 'diff', '--name-only', '--no-renames', '-z', rev, '--'], capture_output=True)
    except OSError: return None
    if r.returncode: return None
    names = [os.fsdecode(x) for x in r.stdout.split(b'\0') if x] + (tree.listed(tree.root, '-o') or [])
    mine = lambda n: n.lower() != plan.lower() and '__pycache__' not in n.split('/') and any(parse.overlap(n.lower(), p.lower()) for p in files)
    return sorted({n for n in names if mine(n)})


def judge(tree, plan, units, u):
    """The verdict on one unit: {status, why, changed, notes, record}."""
    r = recorded(u); out = dict(status='none', why='', changed=None, notes=[], record=r)
    if not r: return out
    files = declared(u, tree); own = tree.match(files, plan) if files else []
    failed = f'the command ended with exit {r["exit"]}: {doctor.cut(r["cmd"], 100)}'
    if r['files'] == UNSETTLED: out.update(status='stale', why='the files changed while the command ran, so the result proves nothing')
    elif not files: out.update(status='stale', why='the unit no longer declares "files:", so nothing can be compared')
    elif total(tree.state(own)) != r['files']:
        rev = r['rev'].removesuffix('+changes'); changed = differing(tree, rev, files, plan)
        if not changed: why = 'its files changed'
        elif rev == r['rev']: why = f'changed since rev {rev}: {doctor.more(changed)}'
        else: why = f'its files changed; not as in rev {rev} (some were already uncommitted then): {doctor.more(changed)}'
        out.update(status='stale', why=why + ('; that run had failed' if r['result'] == 'fail' else ''), changed=changed or None)
    elif r['result'] == 'fail': out.update(status='failed', why=failed)
    else: out['status'] = 'valid'
    if r['deps']:
        now = dependencies(tree, plan, units, u, set(own)); moved = [i for i, h in r['deps'].items() if i in now and now[i] != h]
        if moved: out['notes'].append('a dependency changed: ' + ', '.join(moved))
    return out


# ---- verify

def put(path, i, record):
    """Write the record as the first line under unit i; every other byte stays."""
    path = path.resolve(); old = plans.read(path); parts = re.split(rb'(\r\n|\r|\n)', old)
    units = [u for u in parse.parse(old.decode('utf-8', 'replace')).units if u.id == i]
    if len(units) != 1: raise OSError(f'{i} is {"repeated" if units else "no longer"} in the plan')
    u = units[0]; k = 2 * (u.line - 1); gone = {2 * (n - 1) for n, l in u.below if LINE.match(l)}
    m = MARKER.match(parts[k].decode('utf-8', 'replace').lstrip('\ufeff')); indent = m[1] + ' ' * (len(m[2]) if m[2] else 2)
    end = parts[k + 1] if k + 1 < len(parts) else next(iter(parts[1::2]), b'\n'); line = (indent + record).encode('utf-8', 'replace')
    out = []
    for j in range(0, len(parts), 2):
        if j not in gone: out.append(parts[j] + (parts[j + 1] if j + 1 < len(parts) else b''))
        if j == k:
            if k + 1 < len(parts): out.append(line + end)
            else: out[-1] += end + line
    new = b''.join(out)
    if k < len(parts) - 1 and len(parts) - 1 in gone: new = new.removesuffix(b'\n').removesuffix(b'\r')  # the old record ended the file
    if new != old: plans.replace(path, old, new)


def find(folder, want):
    """(is Git, tree of the current folder, name, plan path, tree of the copy that answers)."""
    top, here, every = plans.snapshot(folder); n, tree = doctor.choose(folder, want, here, every); return top, here, n, tree / n, tree


def load(path):
    plan = parse.parse(plans.read_plan(path)); return plan, {u.id: u for u in reversed(plan.units)}


def record(a):
    try: top, here, n, path, tree = find('.', a.what)
    except doctor.Unanswered as e: print(str(e) + (': ' + doctor.more(e.names, 12) if e.names else '')); return 2
    if tree != here: print(f'nothing run: {n} has no copy in {here.as_posix()}; run verify in {tree.as_posix()}'); return 2
    i = a.unit.upper(); plan, units = load(path); same = [u for u in plan.units if u.id == i]
    if len(same) != 1: print(f'nothing run: {i} is {"repeated" if same else "not"} in {n}'); return 2
    u = same[0]; cmd = a.cmd_text if a.cmd_text is not None else command_of(u.check)
    if not cmd or not cmd.strip(): print(f'nothing run: "check:" of {i} is not clearly a command. Say which: verify {n} {i} --cmd "..."'); return 2
    files = parse.paths(u.text, here, fold=False)
    if not files: print(f'nothing run: {i} declares no "files:", so its evidence could never become stale'); return 2
    before = Tree(here, top); start = before.state(before.match(files, n))
    if not start: print(f'note: no file matches "files:" of {i} yet')
    deps = dependencies(before, n, units, u, set(start))
    rev = plans.git(here, 'rev-parse', '--short', 'HEAD').strip() if before.git else ''
    if rev and any(p != n and any(parse.overlap(p.lower(), q.lower()) for q in files) for p in plans.changes(here)): rev += '+changes'
    print(f'{i} runs{" its check" if a.cmd_text is None else ""}: {mask(cmd)}')
    cwd = os.getcwd()
    try: os.chdir(here); code = logs.run(cmd, a.tail)
    finally: os.chdir(cwd)
    after = Tree(here, top); end = after.state(after.match(files, n))
    moved = sorted(p for p in {*start, *end} if start.get(p) != end.get(p))
    line = (f'- evidence: {"pass" if code == 0 else "fail"} | exit {code} | rev {rev or "none"} | files {UNSETTLED if moved else total(end)}'
            + (' | deps ' + ','.join(f'{k}={v}' for k, v in deps.items()) if deps else '') + f' | {time.strftime("%Y-%m-%d %H:%M:%S")} | {encode(cmd)}')
    try:
        with plans.lock('.', 60, 'evidence not recorded'):
            for left in range(4, -1, -1):  # someone may be editing the plan by hand
                try: put(path, i, line); break
                except OSError:
                    if not left: raise
                    time.sleep(.2)
    except (OSError, SystemExit) as e:
        print(f'evidence not recorded: {e}' if isinstance(e, OSError) else e); return code or 2
    if moved: print(f'{i}: files changed while the command ran ({doctor.more(moved)}): recorded as stale, run verify again')
    else: print(f'{i}: recorded {"pass" if code == 0 else "fail"} in {path.as_posix()}')
    return code


# ---- evidence

def report(folder, want, ids):
    top, here, n, path, tree = find(folder, want); plan, units = load(path); ids = list(dict.fromkeys(x.upper() for x in ids))
    gone = [i for i in ids if i not in units]
    if gone: raise doctor.Unanswered(f'not in {n}: {", ".join(gone)}')
    files = Tree(tree, top); rows = []
    for u in [units[i] for i in ids] if ids else plan.units:
        rows.append(dict(id=u.id, line=u.line, state=u.state, **judge(files, n, units, u)))
    return dict(format=FORMAT, command='evidence', plan=n, tree=tree.as_posix(), units=rows)


def tell(d):
    out = [d['plan'] if os.path.isabs(d['plan']) else f'{d["tree"]}/{d["plan"]}']; none = []
    for u in d['units']:
        r = u['record']
        if not r: none.append(u['id']); continue
        out.append(f'{u["id"]} [{u["state"]}] {u["status"]}' + (f': {u["why"]}' if u['why'] else '') + f'  ({r["time"]}, rev {r["rev"]})')
        if u['status'] == 'valid': out[-1] += f' {doctor.cut(r["cmd"], 100)}'
        out += ['  note: ' + x for x in u['notes']]
    if none: out.append('no evidence: ' + doctor.more(none, 30))
    if not d['units']: out.append('no units')
    return '\n'.join(out)


def show(a):
    os.environ['GIT_OPTIONAL_LOCKS'] = '0'  # only reads
    want, ids = a.what, list(a.units)
    if want and re.fullmatch(r'[uU]\d+', want) and not os.path.isfile(want): want, ids = None, [want, *ids]
    try: d = report('.', want, ids)
    except doctor.Unanswered as e:
        if a.json: print(json.dumps(dict(format=FORMAT, command='evidence', error=str(e), plans=e.names), ensure_ascii=False, indent=1))
        else: print(str(e) + (': ' + doctor.more(e.names, 12) if e.names else ''))
        return 2
    print(json.dumps(d, ensure_ascii=False, indent=1) if a.json else tell(d)); return 0


def commands(sub):
    c = sub.add_parser('verify'); c.add_argument('what'); c.add_argument('unit'); c.add_argument('--cmd', dest='cmd_text'); c.add_argument('--tail', type=int, default=5)
    c.set_defaults(go=record)
    c = sub.add_parser('evidence'); c.add_argument('what', nargs='?'); c.add_argument('units', nargs='*'); c.add_argument('--json', action='store_true'); c.set_defaults(go=show)
