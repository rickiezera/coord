"""run and logs: the full output stays in a temp file, only the signal comes back."""
import collections, json, os, pathlib, re, shutil, subprocess, sys, tempfile, time

BASH = next((b for b in (r'C:\Program Files\Git\bin\bash.exe', '/bin/bash') if os.path.exists(b)), None)
CHUNK = 1 << 20  # a longer line is read in pieces, so memory does not grow with the log
ANSI = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]')
# a word inside a file name or an identifier (error-handling.js, test_error) is not a report
ERR = re.compile(r'(?<![\w\-/\\.])(errors?|erro|err!|fail(ed|s|ure|ures)?|falhou|falha|exception|traceback|fatal|assert(ion)?|panic(ked)?|warnings?)(?![\w\-/\\])(?!\.\w)'
                 r'|(?-i:\w(Error|Exception)\b(?![\-/\\]|\.\w))|(?-i:^E\s{2,})|^\s*● ', re.I)
WARNING = re.compile(r'\bwarn(ing|ings)?\b', re.I)
HARD = re.compile(r'(?<![\w\-/\\.])(errors?|err!|fail(ed|ure)?|fatal|panic)(?![\w\-/\\])|\w(Error|Exception)\b', re.I)
NONE = re.compile(r'\b(0|no|zero) +(\w+ +)?(errors?|fail(ed|s|ures?)?|warnings?)\b|\b(errors?|fail(ed|ures?)?|warnings?) *[:=] *0\b', re.I)
PASSED = re.compile(r'(\.\.\. ok|\bPASSED)\s*(\[[ \d]+%\])?$|^\s*(✓|√|PASS\b|ok\b)')
HINT = re.compile(r'not found|no such file|denied|cannot |can\'t |unrecognized|undefined reference|segmentation fault', re.I)  # failures only
DETAIL = re.compile(r'^\s*(-->|E\s|[-+?] |expected\b|received\b|actual\b|left:|right:|at .+:\d+|\S+\.\w+:\d+[:\s])', re.I)
TRACE = 'Traceback (most recent call last):'
# plain substrings of everything ERR and HINT can match, so most lines of a huge log skip the regexes
ERR_WORDS = ('err', 'fail', 'falh', 'exception', 'traceback', 'fatal', 'assert', 'panic', 'warn', '●')
HINT_WORDS = ('not found', 'no such', 'denied', 'cannot ', "can't ", 'unrecognized', 'undefined ref', 'segmentation')


def folder():
    return pathlib.Path(tempfile.gettempdir()) / 'coord'


def read(path):
    """(line number, is the rest of an over-long line, text) without loading the file."""
    n, rest = 0, False
    with open(path, 'rb') as f:
        for raw in iter(lambda: f.readline(CHUNK), b''):
            n += not rest
            s = raw.decode('utf-8', 'replace').rstrip('\n')
            if '\x1b' in s: s = ANSI.sub('', s)
            yield n, rest, s.rstrip()
            rest = not raw.endswith(b'\n')


def shown(s):
    """What a terminal would leave of a progress bar, plus any redrawn part that reports a problem."""
    if '\r' not in s: return [s]
    parts = [p.rstrip() for p in s.split('\r') if p.strip()]
    return [p for p in parts[:-1] if ERR.search(p)] + parts[-1:] if parts else ['']


def cut(s, at=0, width=240):
    if len(s) <= width: return s
    a = max(0, min(at - width // 3, len(s) - width))
    return ('...' if a else '') + s[a:a + width] + ('...' if a + width < len(s) else '')


def times(s, count):
    return cut(s) + (f'  (x{count})' if count > 1 and s.strip() else '')


class Signal:
    """Fed one displayed line at a time; keeps the problems found, a few lines each."""

    def __init__(self, failed):
        self.failed, self.kinds, self.extra = failed, ({}, {}), 0  # errors, then warnings and hints
        self.block, self.room, self.last = None, 0, 0
        self.trace, self.frame = False, []

    def add(self, lines, weak):
        key = '\n'.join(re.sub(r'\d+', '#', l[1].strip()) for l in (lines[-1:] if len(lines) < 2 else (lines[0], lines[-1])))
        kinds = self.kinds[weak]; self.block = None
        if key in kinds: kinds[key][0] += 1; return
        if len(kinds) >= 500:  # keep the first ones and the newest
            del kinds[list(kinds)[250]]; self.extra += 1
        kinds[key] = [1, lines]
        self.block, self.room, self.last = lines, 3, lines[-1][0]

    def feed(self, item):
        n, s, _ = item
        if self.trace:
            if s.lstrip().startswith('File "'): self.frame = [item]
            elif s[:1].isspace() or not s:
                if len(self.frame) == 1 and s.strip(' ^~'): self.frame.append(item)
            else:
                self.trace = False; self.add(self.frame + [item], False)
            return
        if s.endswith(TRACE): self.trace, self.frame = True, []; return
        if self.block is not None and self.room and n - self.last <= 2 and DETAIL.search(s):
            self.block.append(item); self.room -= 1; self.last = n; return
        low = s.lower()
        if (any(w in low for w in ERR_WORDS) or s[:1] == 'E') and ERR.search(s):
            t = NONE.sub('', s)
            if ERR.search(t) and (self.failed or not PASSED.search(s)):
                self.add([item], bool(WARNING.search(t)) and not HARD.search(t))
        elif self.failed and any(w in low for w in HINT_WORDS) and HINT.search(s): self.add([item], True)

    def close(self):
        if self.trace and self.frame: self.add(self.frame, False)
        self.trace = False

    def pick(self, budget, skip):
        """Blocks that fit the budget: errors before warnings, from both ends, the newest first."""
        chosen, left = [], 0
        for kinds in self.kinds:
            todo = collections.deque((c, [l for l in ls if l[0] not in skip]) for c, ls in kinds.values())
            todo = collections.deque(t for t in todo if t[1]); end = True
            while todo:
                count, ls = todo.pop() if end else todo.popleft(); end = not end
                if len(ls) <= budget: chosen.append((count, ls)); budget -= len(ls)
                else: left += 1
        return sorted(chosen, key=lambda c: c[1][0][0]), left + self.extra


def digest(path, code, tail):
    """(number of lines, the lines to print) for a stored log."""
    failed = code not in (0, None); tail = max(tail, 0)
    sig, end, head, total, held = Signal(failed), collections.deque(maxlen=max(tail, 15)), [], 0, None

    def emit(item):
        sig.feed(item)
        if item[1].strip(): end.append(item)
        if len(head) <= 40: head.append(item)

    for n, _, line in read(path):
        total = n
        for s in shown(line):
            if held and held[1] == s: held[2] += 1; continue
            if held: emit(held)
            held = [n, s, 1]
    if held: emit(held)
    sig.close()
    if total <= 25: return total, [times(s, c) for _, s, c in head]
    if failed and not sig.kinds[0]: tail = max(tail, 15)
    last = list(end)[-tail:] if tail else []
    chosen, left = sig.pick(16 if failed else 8, {l[0] for l in last})
    out = [f'  line {n}' + (f' (x{k})' if k > 1 else '') + f': {cut(s)}'
           for count, ls in chosen for i, (n, s, c) in enumerate(ls) for k in [count if i == 0 and count > 1 else c]]
    if left: out.append(f'  ... {left} other kinds in the file (search it: logs <log> <text>)')
    return total, out + ['  end:'] + ['  ' + times(s, c) for _, s, c in last]


def simple(cmd):
    """One program and its arguments: no pipes, lists, redirections or substitutions."""
    quote, i = '', 0
    while i < len(cmd):
        c = cmd[i]
        if quote == "'": quote = '' if c == "'" else quote
        elif c == '\\': i += 1
        elif c == '`' or cmd.startswith('$(', i): return False
        elif quote: quote = '' if c == quote else quote
        elif c in '\'"': quote = c
        elif c in '|&;<>()\n': return False
        i += 1
    first = (cmd.split() or [''])[0]
    return not quote and '=' not in first and first not in ('', '!', '{', '[[', 'if', 'for', 'while', 'until', 'case', 'time', 'cd', 'source', '.', 'export', 'eval', 'exec')


def find_rtk():
    """Path of a working RTK, or None: another program is also called rtk, and only RTK has `gain`."""
    exe = shutil.which('rtk')
    if not exe: return None
    exe = os.path.abspath(exe)
    on_path = [os.path.normcase(os.path.abspath(d)) for d in os.environ.get('PATH', '').split(os.pathsep) if d]
    if os.path.normcase(os.path.dirname(exe)) not in on_path: return None  # Windows also looks in the current folder
    try: ok = subprocess.run([exe, 'gain'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError): return None
    return pathlib.Path(exe).as_posix() if ok else None


def run(cmd, tail, rtk=False):
    """Noise stays on disk, signal comes back: nothing is lost, the file has every line."""
    actual, filtered = cmd, False
    if rtk:
        exe = find_rtk() if simple(cmd) else None
        if exe: actual, filtered = f'"{exe}" {cmd}', True
        else: print('rtk not used: ' + ('not installed, or another program named rtk' if simple(cmd) else 'only for a single simple command'))
    sys.stdout.flush()
    t = time.time(); d = folder(); d.mkdir(exist_ok=True)
    fd, name = tempfile.mkstemp('.log', f'{time.strftime("%m%d_%H%M%S")}_{os.getpid()}_', d)  # unique, private
    f = pathlib.Path(name)
    with open(fd, 'wb') as o:
        code = subprocess.run([BASH, '-c', actual] if BASH else actual, shell=not BASH, stdout=o, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL).returncode
    seconds = time.time() - t
    total, out = digest(f, code, tail)
    try:  # what `logs` lists; the command may hold secrets, so the file is private
        with open(os.open(f.with_suffix('.json'), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as o:
            json.dump(dict(cmd=cmd, code=code, lines=total, filtered=filtered), o)
    except OSError: pass
    label = 'output filtered by rtk (not raw)' if filtered else 'full output'
    print(f'exit {code}, {seconds:.0f} s, {total} lines, {label}: {f.as_posix()}')
    if out: print('\n'.join(out))
    return code


def stored():
    """Logs in the coord folder, newest first."""
    found = []
    for f in folder().glob('*.log'):
        try:
            if not f.is_symlink() and f.is_file(): found.append((f.stat().st_mtime, f.name, f))
        except OSError: pass
    return [f for _, _, f in sorted(found, reverse=True)]


def note(f):
    try:
        n = json.loads(f.with_suffix('.json').read_text(encoding='utf-8'))
        return n if isinstance(n, dict) else {}
    except (OSError, ValueError): return {}


def latest():
    files = stored()
    if not files: print(f'no logs in {folder().as_posix()}'); return 0
    print(f'{len(files)} logs in {folder().as_posix()} (commands are kept there in .json files)')
    for f in files[:8]:
        n, st = note(f), f.stat(); age = max(0, time.time() - st.st_mtime)
        age = next(f'{int(age // s)}{u}' for s, u in ((86400, 'd'), (3600, 'h'), (60, 'm'), (1, 's')) if age >= s or s == 1)
        size = f'{n["lines"]} lines' if 'lines' in n else f'{st.st_size} bytes'
        extra = (f', exit {n["code"]}' if 'code' in n else '') + (', rtk-filtered' if n.get('filtered') else '')
        cmd = ' '.join(str(n.get('cmd', '')).split())
        print(f'  {f.name}  {age} ago, {size}{extra}' + (f'  $ {cut(cmd, width=80)}' if cmd else ''))
    return 0


def locate(which):
    files = stored()
    if which == 'last': return files[0] if files else None
    if os.path.dirname(which): return pathlib.Path(which) if os.path.isfile(which) else None
    match = [f for f in files if f.name == which] or [f for f in files if which in f.name]
    if len(match) > 1: print(f'{len(match)} logs match, newest used')
    if match: return match[0]
    return pathlib.Path(which) if os.path.isfile(which) else None


def search(a):
    def bad(why): print(why, file=sys.stderr); return 2

    if a.log is None:
        if a.text is not None or a.lines or a.regex: return bad('name a log: last, part of a name, or a path')
        return latest()
    first, final, pattern = 1, None, None
    if a.lines is not None:
        m = re.fullmatch(r'(\d+)(-(\d*))?', a.lines)
        if m: first, final = int(m[1]), int(m[3]) if m[3] else None if m[2] else int(m[1])
        if not m or first < 1 or (final is not None and final < first): return bad(f'--lines takes A-B, not {a.lines!r}')
    if a.context < 0 or (a.max is not None and a.max < 1): return bad('--context takes 0 or more, --max 1 or more')
    if a.text is not None:
        try: pattern = re.compile(a.text if a.regex else re.escape(a.text), re.I)
        except re.error as e: return bad(f'invalid regex {a.text!r}: {e}')
    f = locate(a.log)
    if f is None: print(f'no such log: {a.log}'); return 1
    if pattern is None and a.lines is None:
        code = note(f).get('code'); total, out = digest(f, code, 5)
        print(f'exit {"unknown" if code is None else code}, {total} lines: {f.as_posix()}')
        if out: print('\n'.join(out))
        return 0
    print(f'log: {f.as_posix()}')
    limit = a.max or (10 if pattern else 200)
    before, after, printed, matches, carry, hit = collections.deque(maxlen=a.context), 0, 0, 0, '', 0
    last_n = 0
    for n, rest, line in read(f):
        if n < first: continue
        if final is not None and n > final: break
        last_n = n
        if pattern is None:
            if printed == limit: print(f'  ... more lines: --lines {n}-{final or ""}'); break
            for s in shown(line): print(f'  line {n}: {cut(s, width=1000)}' + (f' [{len(s)} chars]' if len(s) > 1000 else ''))
            printed += 1; continue
        text, carry = (carry if rest else '') + line, line[-1000:]
        found = next(((p, m) for p in text.split('\r') for m in [pattern.search(p)] if m), None)
        if found and n != hit:
            hit = n; matches += 1
            if matches <= limit:
                for k, s in before:
                    if k > printed and k < n: print(f'  line {k}- {cut(s)}')
                print(f'  line {n}: {cut(found[0].rstrip(), found[1].start())}'); printed, after = n, a.context
        elif after and n != printed:
            print(f'  line {n}- {cut(shown(line)[-1])}'); printed, after = n, after - 1
        if a.context: before.append((n, shown(line)[-1]))
    if pattern is None:
        if not printed: print(f'no line {first} in the log')
        return 0 if printed else 1
    if matches > limit: print(f'  ... {matches - limit} more matching lines (--max {matches} shows all)')
    if not matches: print('not found' + (f' in lines {a.lines}' if a.lines else f' in {last_n} lines'))
    return 0 if matches else 1


def commands(sub):
    c = sub.add_parser('run'); c.add_argument('what', nargs='?', default=''); c.add_argument('--tail', type=int, default=5)
    c.add_argument('--rtk', action='store_true'); c.set_defaults(go=lambda a: run(a.what, a.tail, a.rtk))
    c = sub.add_parser('logs'); c.add_argument('log', nargs='?'); c.add_argument('text', nargs='?')
    c.add_argument('--regex', action='store_true'); c.add_argument('--context', type=int, default=0)
    c.add_argument('--max', type=int); c.add_argument('--lines'); c.set_defaults(go=search)
