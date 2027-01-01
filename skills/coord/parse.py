"""The one reader of plan files. Pure functions over text: nothing here runs Git or writes.

parse(text) -> Plan: title, sessions. plan.units is every unit in file order. Line numbers start at 1.
  Session: n (its position, the N of `run sN`), line, title, units, stop (text of its Stop line, None without one), stop_line,
           approved ('YYYY-MM-DD' or None), approval_error (the text of an approval that cannot be read; approved is None then)
  Unit:    line, id ('U3'), state (' ', '~', 'x', '!'; anything else is invalid, see STATES), title, files, uses, after, check,
           after_unread (what `after` says that is not an id; '' normally), extra ({key: value} of other fields), base, time,
           session (the n above), below ([(line, text)] indented under it), text (the line from its id on, as boxes() gives it)
  files, uses, after, check are None when the line does not declare them; `none` gives []. after has every id of a range.
  A session is a heading called S1, Phase 2..., or one with checkboxes or a Stop below it; units under no such heading make one too.
  Code blocks and table rows are never units here. marks() and boxes(), which list, clash and claim use, read table rows and boxes without
  an id too, and skip code blocks: see skipped(). A block that never closes hides nothing: it is read as plain text (plan.open_fence).
problems(plan, tree) -> [(line, 'error' or 'warning', message)], errors first.
shared(units, tree) -> {what two open units both need: [(id, id)]}, for units that no dependency puts in order.
"""
import collections, dataclasses, datetime, pathlib, re, typing

BOX = re.compile(r'(?m)^\s*(?:[-*+]|\d+[.)]|\|)?\s*(U\d+\s*)?\[([ xX~!])\]\s*(.*)$')
NEXT = re.compile(r'(?mi)^#+\s*(?:pr[óo]xim|next)[^\n]*\n+([^\n#]+)')
STAMP = re.compile(r'\(base\s+([^,()]*?)\s*,\s*(\d{4}-\d\d-\d\d[T ]+\d\d:\d\d(?::\d\d)?)\s*\)', re.I)
STOP = re.compile(r'\W*(stop|pare|parar)\b', re.I)
STATES = (' ', '~', 'x', '!')
# a Stop line proper, not a sentence that starts with the word: in bold, or followed by a colon, a dash or nothing
GATE = re.compile(r'\s*(?:[-+>]\s+|\*\s+)?(?:(?:\*\*|__)\W*(?:stop|pare|parar)\b[*_]*\s*[:.–—-]?|[*_]*(?:stop|pare|parar)\b[*_]*\s*(?:[:–—-]|$))(.*)', re.I)
APPROVED = re.compile(r'\(\s*approved\b([^()]*)\)?', re.I)
HEADING = re.compile(r' {0,3}(#{1,6})\s+(.*?)[\s#]*$')
NUMBERED = re.compile(r'\W*(?:s|session|sess[ãa]o|phase|fase|stage|etapa|sprint|milestone)\s*[-#]?\s*\d+\b', re.I)
ASIDE = re.compile(r'\W*(?:decis|log\b|notes?\b|notas?\b|rules?\b|regras?\b)', re.I)
ID = re.compile(r'[^\w(]*(U\d+)\b(?!\s*[–—-]\s*U?\d|\.\d)', re.I)
BAD = re.compile(r'\s*(?:[-*+]|\d+[.)])\s+(?:\[([^\[\]]{0,10})\](?!\()\s*(\W*U\d+\b.*)|(U\d+)\s*\[([^\[\]]?)\]\s*(.*\|.*))$', re.I)
FIELD = re.compile(r'(?<!\|)\|\s*([^\W\d][\w-]+)\s*:(?!//)')


@dataclasses.dataclass
class Unit:
    line: int
    id: str
    state: str
    title: str
    files: typing.Optional[list]
    uses: typing.Optional[list]
    after: typing.Optional[list]
    after_unread: str
    check: typing.Optional[str]
    extra: dict
    base: typing.Optional[str]
    time: typing.Optional[str]
    text: str
    session: int = 0
    below: list = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class Session:
    line: int
    title: str
    n: int = 0
    units: list = dataclasses.field(default_factory=list)
    stop: typing.Optional[str] = None
    stop_line: int = 0
    approved: typing.Optional[str] = None
    approval_error: str = ''


@dataclasses.dataclass
class Plan:
    title: str
    sessions: list
    open_fence: int = 0  # line of a code block that never closes; it is read as plain text
    hidden: list = dataclasses.field(default_factory=list)  # (line, id) of units found only inside code blocks

    @property
    def units(self): return [u for s in self.sessions for u in s.units]


def decode(raw):
    return re.sub('\r\n?', '\n', raw.decode('utf-8-sig', 'replace'))


def every_mark(s):
    out = []; line = 1; at = 0
    for m in BOX.finditer(s):
        line += s.count('\n', at, m.start(2)); at = m.start(2); out.append((line, m[2].lower(), ((m[1] or '').strip() + ' ' + m[3]).strip()))
    return out


def skipped(s, found=None):
    """Numbers of the lines in code blocks that do not count: all of them or, in a plan with no unit outside the blocks (an older
    format, whose boxes were always listed wherever they are), only the lines of example units."""
    code = {i + 1 for i in fences(s.split('\n'))[0]} if '```' in s or '~~~' in s else set()
    if not code: return code
    ids = {n for n, _, x in (every_mark(s) if found is None else found) if uid(x)}
    return code if ids - code else code & ids


def marks(s):
    """(line, mark, text from the id on) of every box that counts."""
    found = every_mark(s); skip = skipped(s, found); return [f for f in found if f[0] not in skip]


def boxes(s):
    return [(m, x) for _, m, x in marks(s)]


def uid(x):
    return (re.match(r'[^\w(]*(U\d+)\b', x, re.I) or ['', ''])[1].upper()


def declared(text, name):
    """What is written after `| name:` in a unit line, up to the next bar; None when it is not there."""
    m = re.search(r'\|\s*' + name + r'\s*:([^|]*)', text, re.I)
    return m and m[1]


def field(text, name):
    """The value of `| name: ...` in a unit line; None when the unit does not declare it."""
    v = declared(text, name)
    return None if v is None else [x for x in (re.sub(r'\([^()]*\)(?=\s|$)|`', '', p).strip() for p in re.split(r'[,;](?![^{}]*\})', v)) if x and x.lower() not in ('none', '-')]


def paths(text, tree, fold=True):
    """The unit's files, relative to the tree and in lower case (Windows and macOS ignore case) unless fold is False."""
    raw = field(text, 'files?')
    if raw is None: return None
    out = []
    for p in raw:
        for q in [p] if ' ' not in p or (tree / p).exists() else p.split():
            q = q.replace('\\', '/'); root = tree.as_posix() + '/'
            if fold: q = q.lower()
            out.append(re.sub(r'^(\./)+', '', q[len(root):] if q.lower().startswith(root.lower()) else q).strip('/') or '.')
    return out


def overlap(a, b):
    """Same path, one inside the other, or a pattern (* ? {a,b}) that may reach the other. [x] is literal: some frameworks use it in names."""
    inside = lambda x, y: y == '.' or x == y or x.startswith(y + '/')
    base = lambda p: '/'.join(p.split('/')[:next(i for i, s in enumerate(p.split('/')) if re.search(r'[*?{]', s))]) or '.'
    wild = [bool(re.search(r'[*?{]', p)) for p in (a, b)]
    if not any(wild): return inside(a, b) or inside(b, a)
    if all(wild): return inside(base(a), base(b)) or inside(base(b), base(a))
    glob_, p = (a, b) if wild[0] else (b, a)
    try: return inside(base(glob_), p) or bool(pattern(glob_).fullmatch(p))
    except re.error: return True


def pattern(glob_):
    """The regex of a `files:` pattern: a path it names, or anything inside it. re.error when it cannot be read."""
    turn = {'**/': '(?:.*/)?', '**': '.*', '*': '[^/]*', '?': '[^/]', '{': '(?:', '}': ')', ',': '|'}
    return re.compile(''.join(turn.get(t) or re.escape(t) for t in re.findall(r'\*\*/|\*\*|.', glob_)) + '(?:/.*)?')


def resources(xs):
    """Names of `uses` in a form that can be compared: {plain form: as written}."""
    return {re.sub(r'\W+', ' ', x.lower()).strip(): x for x in xs or []}


def dependencies(value):
    """`U1, U3-U5 (note)` -> (['U1', 'U3', 'U4', 'U5'], what is not an id)."""
    while True:
        bare = re.sub(r'\([^()]*\)', ' ', value)
        if bare == value: break
        value = bare
    ids = []; value = re.sub(r'`\s*(U\d+)\s*`', r'\1', value.split('(')[0], flags=re.I); far = []
    def other(m): far.append(m[0].strip()); return ' '
    # `other_plan` U8, or U8 of `other_plan`: a unit of another plan, never the one with that number here
    value = re.sub(r'\bU\d+\s+(?:of|from|de|do|da)\s+`[^`]+`[^,;]*|`[^`]+`[^,;]*\bU\d+[^,;]*', other, value, flags=re.I)
    def take(m):
        a, b = m[1], m[2] or m[1]; lo, hi = sorted((int(a), int(b)))
        if hi - lo > 200: return m[0]
        ids.extend('U' + (str(i).zfill(len(a)) if a[0] == '0' else str(i)) for i in range(lo, hi + 1)); return ' '
    rest = re.sub(r'\bU(\d{1,9})(?:\s*(?:[–—-]|\.\.)\s*U?(\d{1,9}))?\b', take, value, flags=re.I)
    unread = '' if not re.search(r'\w', re.sub(r'\b(?:none|and|e)\b', '', rest, flags=re.I)) else ' '.join(rest.split()).strip(' ,;')
    return list(dict.fromkeys(ids)), ', '.join([unread] * bool(unread) + far)


def unit(line, state, text):
    m = ID.match(text); fields = list(FIELD.finditer(text)); stamp = STAMP.search(text); extra = {}; check = None
    for f, after in zip(fields, fields[1:] + [None]):  # a bar that starts no field belongs to the value: `check: a | tail -1`
        key = f[1].lower(); value = text[f.end():after.start() if after else len(text)].strip()
        if key == 'check': check = check or value or None
        elif key not in ('file', 'files', 'uses', 'after'): extra.setdefault(key, value)
    title = STAMP.sub('', text[m.end():fields[0].start() if fields else len(text)])
    title = re.sub(r'^[*_`]*\s*(?:[:.–—-]\s+)?', '', title).strip()
    if '**' in m[0]: title = title.replace('**', '', 1).strip()
    said = lambda name: (declared(text, name) or '').strip()
    after, unread = dependencies(said('after')) if said('after') else (None, '')
    return Unit(line, m[1].upper(), state, title, field(text, 'files?') if said('files?') else None, field(text, 'uses'), after, unread, check, extra,
                stamp and stamp[1], stamp and stamp[2], text)


def read_unit(line, l):
    """The unit written in this line, or None."""
    if l.lstrip().startswith('|'): return None
    m = BOX.match(l)
    if m: state, text = boxes(l)[0]
    else:
        m = BAD.match(l)
        if not m: return None
        state, text = (m[1], m[2]) if m[3] is None else (m[4], f'{m[3]} {m[5]}')
        if len(state.strip()) > 1 and not FIELD.search(text): return None  # `- [note] U3 ...` in a log
    return unit(line, state, text) if ID.match(text) else None


def fences(lines):
    """Indexes of the lines in code blocks, and the index of a block that never closes."""
    inside = set(); start = None
    for i, l in enumerate(lines):
        m = re.match(r'\s*(?:[-*+]\s+)?(`{3,}(?=[^`]*$)|~{3,})(.*)', l)
        if start is None:
            if m: start, mark = i, m[1]
        elif m and m[1].startswith(mark) and not m[2].strip(): inside.update(range(start, i + 1)); start = None
    return inside, start


def set_stop(s, line, text):
    s.stop_line = line; s.approved = None; s.approval_error = ''; m = APPROVED.search(text)
    if m:
        said = m[1].strip(); last = not text[m.end():].strip(' \t*_.')
        try: ok = re.fullmatch('[0-9]{4}-[0-9]{2}-[0-9]{2}', said) and datetime.date(*map(int, said.split('-')))
        except ValueError: ok = None
        if ok and last and m[0].endswith(')'): s.approved = said; text = text[:m.start()]
        elif len(said.split()) < 2 or re.match(r'\W*(\d|by\b|on\b)', said, re.I): s.approval_error = m[0].strip()
    s.stop = text.strip(' \t*_')


def parse(text):
    lines = re.sub('\r\n?', '\n', text.lstrip('\ufeff')).split('\n'); code, unclosed = fences(lines)
    heads = {i: (len(m[1]), m[2].strip()) for i, l in enumerate(lines) if i not in code for m in [HEADING.match(l)] if m}
    tops = [t for n, t in heads.values() if n == 1]
    sessions = []; cur = Session(1, ''); level = 7; last = None; depth = 0  # cur joins sessions once something shows that it is one
    indent = lambda l: len(l.expandtabs(4)) - len(l.expandtabs(4).lstrip())
    known = lambda: any(cur is s for s in sessions)
    for i, l in enumerate(lines):
        if i in code or not l.strip(): continue
        if i in heads:
            n, title = heads[i]; last = None; numbered = bool(NUMBERED.match(title)) and (n > 1 or len(tops) > 1)
            if numbered or n <= level or not known():  # a deeper heading is part of the session
                cur = Session(i + 1, title); level = 7 if n == 1 and not numbered else n
                if numbered: sessions.append(cur)
            continue
        u = read_unit(i + 1, l)
        if u:
            if not known(): sessions.append(cur)
            cur.units.append(u); last, depth = u, indent(l); continue
        gate = GATE.match(l)
        if gate and (known() or sessions and not ASIDE.match(cur.title)):
            if not known(): sessions.append(cur)
            set_stop(cur, i + 1, gate[1]); last = None; continue
        if last and indent(l) > depth: last.below.append((i + 1, l)); continue
        last = None
        if not known() and BOX.match(l): sessions.append(cur)
    for n, s in enumerate(sessions, 1):
        s.n = n
        for u in s.units: u.session = n
    plan = Plan(tops[0] if tops else '', sessions, 0 if unclosed is None else unclosed + 1); real = {u.id for u in plan.units}
    plan.hidden = [(i + 1, u.id) for i in sorted(code) for u in [read_unit(i + 1, lines[i])] if u and u.id not in real]
    return plan


def reach(units):
    """{id: every id it waits for, directly or not}; units is {id: Unit}."""
    out = {}
    for i in units:
        seen = set(); todo = list(units[i].after or [])
        while todo:
            d = todo.pop()
            if d in units and d not in seen: seen.add(d); todo += units[d].after or []
        out[i] = seen
    return out


def cycles(units):
    """Each group of units that wait for one another, as the path that shows it: ['U1', 'U3', 'U1']."""
    deps = {i: [d for d in u.after or [] if d in units and d != i] for i, u in units.items()}; left = dict.fromkeys(units); out = []
    while True:
        while True:
            free = [i for i in left if not any(d in left for d in deps[i])]
            if not free: break
            for i in free: del left[i]
        if not left: return out
        path = [next(iter(left))]
        while path[-1] not in path[:-1]: path.append(next(d for d in deps[path[-1]] if d in left))
        loop = path[path.index(path[-1]):-1]; k = min(range(len(loop)), key=lambda j: units[loop[j]].line)
        loop = loop[k:] + loop[:k]; out.append(loop + loop[:1])
        for i in loop: del left[i]


def some(xs, n=6):
    return ', '.join(xs[:n]) + (f' and {len(xs) - n} more' if len(xs) > n else '')


def shared(units, tree):
    todo = [u for u in units.values() if u.state in (' ', '~')]; before = reach(units); pairs = collections.defaultdict(list)
    files = {u.id: paths(u.text, tree) or [] for u in todo}; uses = {u.id: resources(u.uses) for u in todo}
    for k, a in enumerate(todo):
        for b in todo[k + 1:]:
            if a.id in before[b.id] or b.id in before[a.id]: continue
            same = {max(p, q, key=len) for p in files[a.id] for q in files[b.id] if overlap(p, q)}
            for x in sorted(same) + ['uses ' + uses[a.id][w] for w in uses[a.id] if w in uses[b.id]]: pairs[x].append((a.id, b.id))
    return pairs


def together(units, tree):
    """Open units that no dependency puts in order and that need the same thing, one line for each set of pairs."""
    lines = collections.defaultdict(list)
    for x, ps in shared(units, tree).items(): lines[tuple(ps)].append(x)
    out = []
    for ps, same in lines.items():
        ids = list(dict.fromkeys(i for p in ps for i in p)); ids.sort(key=lambda i: units[i].line)
        if len(ps) == len(ids) * (len(ids) - 1) // 2: who = some(ids, 20)
        else: who = some([f'{a} with ' + ', '.join(b for c, b in ps if c == a) for a in dict.fromkeys(a for a, _ in ps)], 8)
        out.append((units[ids[0]].line, f'cannot run at the same time: {who} (share {some(same, 3)})'))
    return out


def problems(plan, tree=pathlib.Path('.'), pairs=True):
    """What is wrong with a plan. Errors are what makes running it unsafe; a plan in another format has none. pairs: also say what cannot run at the same time."""
    if not plan.units: return [(1, 'warning', 'no units such as "- [ ] U1 goal | files: ...": not in the format of /coord, nothing to check')]
    bad, warn, units = [], [], {}
    for u in plan.units:
        if u.id in units: bad.append((u.line, f'{u.id} is repeated, first in line {units[u.id].line}'))
        else: units[u.id] = u
        if u.state not in STATES: bad.append((u.line, f'{u.id} has an invalid state [{u.state}]: use [ ], [~], [x] or [!]'))
    missing = collections.defaultdict(list)
    for u in plan.units:
        for d in u.after or []:
            if d == u.id: bad.append((u.line, f'{u.id} depends on itself'))
            elif d not in units: bad.append((u.line, f'{u.id} depends on {d}, which does not exist'))
            elif u.state in ('x', '~') and units[d].state in (' ', '~', '!'): warn.append((u.line, f'{u.id} is [{u.state}] but depends on {d}, which is [{units[d].state}]'))
        if u.after_unread: warn.append((u.line, f'{u.id}: "after" has text that is not a unit: {u.after_unread[:60]}'))
        if u.state == '~' and not u.time: warn.append((u.line, f'{u.id} is [~] without "(base <commit>, <date time>)"'))
        gone = [k for k in ('files', 'after', 'check') if getattr(u, k) is None]
        if gone: missing[', '.join(gone)].append(u)
    for gone, us in missing.items(): warn.append((us[0].line, f'no {gone} in ' + some([u.id for u in us], 20)))
    for path in cycles(units): bad.append((units[path[0]].line, 'cycle, each waits for the next: ' + ' -> '.join(path)))
    for s in plan.sessions:
        if s.approval_error: bad.append((s.stop_line, f'approval not understood: {s.approval_error}: end the Stop line with (approved YYYY-MM-DD)'))
    silent = [s for s in plan.sessions if s.units and s.stop is None]
    if silent: warn.append((silent[0].line, 'no Stop line in ' + some([f'session {s.n}' + (f' "{s.title[:40]}"' if s.title else '') for s in silent])))
    if plan.open_fence: warn.append((plan.open_fence, 'this code block never closes; what follows was read as plain text'))
    for n, i in plan.hidden: warn.append((n, f'{i} is only inside a code block, so it is not a unit: is an earlier block left open?'))
    groups = together(units, tree) if pairs else []; warn += groups[:8]
    if len(groups) > 8: warn.append((groups[8][0], f'{len(groups) - 8} more groups of units that cannot run at the same time'))
    return [(n, kind, x) for kind, found in (('error', bad), ('warning', warn)) for n, x in sorted(found)]
