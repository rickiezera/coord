"""ready: what can start now in a plan and why the rest cannot. doctor: what is inconsistent in the plans.

Both only read: no file, lock or process is left behind. With --json, stdout is one object with "format": 1 (raised when a key changes
meaning or goes away; new keys may appear). When the command cannot answer (exit 2) it is {format, command, error, plans: [candidates]}.

ready --json: format, command, plan, tree, old_format, loose_items, errors, in_progress, executable, waiting_dependencies,
              waiting_approval, blocked, batches, pairs, other_copies
  Each open unit is in exactly one of the four groups. All groups: id, line, session, title, state; and besides
  in_progress           since, base
  executable            notes
  waiting_dependencies  waits_for: [{id, state, done_in: [trees whose copy says x]}], stops, notes
  waiting_approval      stops: [{session, line, text, closed (every unit up to it is done)}], notes
  blocked               reasons
  notes and reasons     [{kind, text, share, plan, unit, since, tree}]; kinds in reasons: marked ([!]), structure, after, depends (on a unit
                        that is blocked for one of these three), busy, unknown, no_files; in notes: any of conflicts() in plans.py
                        (merge, changed and differ never block), and no_after
  batches               [[ids that can run together]], the first being the one to start with; pairs: [{a, b, share}] that cannot
  errors                [{line, message}] of parse.problems(); loose_items: open boxes without an id, which no group has
  other_copies          [{tree, units}]: units whose state is another one in that copy of the plan
doctor --json: format, command, plans: [{plan, tree, units, open, old_format}], counts: {error, warning, info}, findings
  findings              [{severity, code, plan, tree, line, unit, message, next, details}]; line, unit, next and details may be null. Codes:
                        structure, format, copies_differ, started, started_twice, in_conflict, unreadable, unchanged, only_loose_items,
                        missing_files, unknown_base, missing_tree, evidence_stale, evidence_failed (an [x] unit whose recorded test no
                        longer holds or failed), no_evidence (info: [x] units without one, in a plan that records them)
"""
import collections, datetime, functools, json, os, pathlib, re, subprocess, time

import evidence, parse, plans

FORMAT = 1
STALE_DAYS = 14   # open work, no change in the plan for this long and newer commits in the repository
OLD_MARK = 24     # hours after which a [~] is worth asking about
CAP = 12          # units shown in each group
FINDINGS = 40


class Unanswered(Exception):
    def __init__(self, message, names=()): super().__init__(message); self.names = list(names)


def cut(x, n=80):
    x = ' '.join(x.split()); return x if len(x) <= n else x[:n - 3] + '...'


def count(n, what): return f'{n} {what}' + 's' * (n != 1)


def more(xs, n=6): return ', '.join(xs[:n]) + (f' and {len(xs) - n} more' if len(xs) > n else '')


def choose(folder, want, here, every):
    """(name, tree) of the plan: the copy of the current tree, which is the one claim marks, or else the one list shows. A file path is that file."""
    f = pathlib.Path(folder) / want if want else None
    if f and f.is_file():
        f = f.resolve()
        for n, t, _ in every:
            if t / n == f: return n, t
        n = f.relative_to(here).as_posix() if here in f.parents else f.as_posix(); every.append((n, here, plans.read_plan(f))); return n, here
    names = list(dict.fromkeys(n for n, _, _ in every)); active = [n for n in names if any(m == n and s is not None and plans.has_work(n, s) for m, _, s in every)]
    if want is None:
        if len(active) != 1: raise Unanswered('several plans have open work, name one' if active else 'no plan with open work found', active)
        return active[0], home_of(folder, here, every, active)[active[0]]
    hit = [r[1] for r in plans.match([(None, n) for n in active], want) or plans.match([(None, n) for n in names], want)]
    if len(hit) != 1: raise Unanswered(f'{len(hit) or "no"} plans match "{want}"', hit or active)
    return hit[0], home_of(folder, here, every, hit)[hit[0]]


def home_of(folder, here, every, names):
    """{name: the tree whose copy speaks for the plan}; Git is asked only about plans that the current tree does not have."""
    out = {n: here for n, t, s in every if n in names and t == here and s is not None}; away = set(names) - set(out)
    if away: out.update({r[1]: pathlib.Path(r[0][1]).resolve() for r in plans.scan(folder, True, away)})
    gone = [n for n in names if n not in out]
    if gone: raise Unanswered('cannot read ' + more(gone), gone)
    return out


def when(stamp):
    try: return datetime.datetime.fromisoformat(re.sub(r'[T ]+', ' ', stamp))
    except (TypeError, ValueError): return None


def hours(stamp):
    t = when(stamp); return None if t is None else max(0, (datetime.datetime.now() - t).total_seconds() / 3600)


def age(h): return 'an unknown time' if h is None else f'{h * 60:.0f} min' if h < 1 else f'{h:.0f} h' if h < 48 else f'{h / 24:.0f} days'


def reason(kind, text, **more): return dict(dict(kind=kind, text=text, share=[], plan=None, unit=None, since=None, tree=None), **more)


def loose_items(plan, text):
    """(line, text) of the open boxes that are not units of the parser: no id, or in a table."""
    ids = {u.id for u in plan.units}; return [(l, x) for l, m, x in parse.marks(text) if m != 'x' and plans.uid(x) not in ids]


# ---- ready

def own_faults(plan):
    """{line of a unit: reasons it cannot run whatever the others do}."""
    by = collections.defaultdict(list); out = collections.defaultdict(list)
    for u in plan.units: by[u.id].append(u)
    for path in parse.cycles({i: us[0] for i, us in by.items()}):
        for i in path[1:]: out[by[i][0].line].append(reason('structure', 'dependency cycle: ' + ' -> '.join(path)))
    for u in plan.units:
        add = lambda kind, text: out[u.line].append(reason(kind, text))
        if u.state == '!': add('marked', 'marked [!]')
        elif u.state not in parse.STATES: add('structure', f'invalid state [{u.state}]')
        if len(by[u.id]) > 1: add('structure', f'{u.id} is repeated, lines ' + ', '.join(str(x.line) for x in by[u.id]))
        if u.id in (u.after or []): add('structure', 'depends on itself')
        gone = [d for d in u.after or [] if d not in by]
        if gone: add('structure', f'depends on {", ".join(gone)}, which does not exist')
        if u.after_unread: add('after', f'"after" not understood: {cut(u.after_unread, 60)}')
    return by, out


def open_stops(plan, begun):
    """{session number: its earlier Stops that nobody is known to have approved}. Work begun after a Stop shows that it was approved;
    begun: ids started or done in any copy of the plan."""
    last = max([u.session for u in plan.units if u.id in begun], default=0); out = {}; stops = []; closed = True
    for s in plan.sessions:
        out[s.n] = list(stops); closed = closed and all(u.state == 'x' for u in s.units)
        if s.stop is not None and not s.approved and s.n >= last: stops.append(dict(session=s.n, line=s.stop_line, text=s.stop, closed=closed))
    return out


def ready(folder, want):
    top, here, every = plans.snapshot(folder); n, tree = choose(folder, want, here, every); g = plans.context(top, tree, every, n)
    text = next(s for m, t, s in every if (m, t) == (n, tree)); plan = parse.parse(text); by, faults = own_faults(plan)
    copies = {t: {plans.uid(x): m for m, x in b if plans.uid(x)} for m, t, b in g.plans if m == n and t != tree}
    begun = {u.id for u in plan.units if u.state in ('~', 'x')} | {i for c in copies.values() for i, m in c.items() if m in ('~', 'x')}
    stops = open_stops(plan, begun); is_open = lambda i: any(u.state != 'x' for u in by.get(i, ()))
    out = dict(format=FORMAT, command='ready', plan=n, tree=tree.as_posix(), old_format=not plan.units, loose_items=len(loose_items(plan, text)),
               errors=[dict(line=l, message=x) for l, kind, x in parse.problems(plan, tree, pairs=False) if kind == 'error'],
               in_progress=[], executable=[], waiting_dependencies=[], waiting_approval=[], blocked=[])
    free = {}
    for u in plan.units:
        if u.state == 'x': continue
        row = dict(id=u.id, line=u.line, session=u.session, title=cut(u.title, 200), state=u.state)
        if u.state == '~': out['in_progress'].append({**row, 'since': u.time, 'base': u.base}); continue
        direct = [d for d in u.after or [] if d != u.id and is_open(d)]; seen = set(); todo = direct[::-1]; reasons = list(faults.get(u.line, ()))
        while todo:  # a finished unit ends the chain: what it waited for no longer matters
            d = todo.pop()
            if d in seen or d == u.id: continue
            seen.add(d); todo += [e for v in by[d] for e in v.after or [] if is_open(e)]
            for v in by[d]:
                if faults.get(v.line) and v.state != 'x': reasons.append(reason('depends', f'depends on {d}: {faults[v.line][0]["text"]}', plan=n, unit=d))
        if reasons: out['blocked'].append({**row, 'reasons': list({r['text']: r for r in reasons}.values())}); continue
        # what a unit waits for is no conflict with it
        met = [c for c in plans.conflicts(g, u.id, ' ', u.text) if not (c['plan'] == n and c['unit'] in seen)]; stop = [c for c in met if c['kind'] in plans.STOPS]
        if u.after is None: met.append(reason('no_after', '"after" is not declared: taken as none'))
        if direct:
            waits = [dict(id=d, state=next(v.state for v in by[d] if v.state != 'x'), done_in=[t.as_posix() for t, c in copies.items() if c.get(d) == 'x']) for d in direct]
            out['waiting_dependencies'].append({**row, 'waits_for': waits, 'stops': stops[u.session], 'notes': met})
        elif stops[u.session]: out['waiting_approval'].append({**row, 'stops': stops[u.session], 'notes': met})
        elif stop: out['blocked'].append({**row, 'reasons': stop})
        else: out['executable'].append({**row, 'notes': met}); free[u.id] = u
    pairs = collections.defaultdict(list)
    for x, ps in parse.shared(free, tree).items():
        for p in ps: pairs[p].append(x)
    turns = []
    for i in free:
        b = next((b for b in turns if not any((j, i) in pairs for j in b)), None)
        if b is None: turns.append([i])
        else: b.append(i)
    mine = {u.id: u.state for u in plan.units}
    out.update(batches=turns, pairs=[dict(a=a, b=b, share=x) for (a, b), x in pairs.items()],
               other_copies=[dict(tree=t.as_posix(), units=d) for t, c in copies.items() for d in [[i for i in dict.fromkeys([*mine, *c]) if mine.get(i) != c.get(i)]] if d])
    return out


def tell_ready(d):
    out = [f'{d["tree"]}/{d["plan"]}' if not pathlib.Path(d['plan']).is_absolute() else d['plan']]
    def group(label, rows, line):
        if rows: out.append(label + ':'); out.extend('  ' + line(r) for r in rows[:CAP])
        if len(rows) > CAP: out.append(f'  ... {len(rows) - CAP} more: ' + more([r['id'] for r in rows[CAP:]], 20))
    def notes(r, kinds=None): return ''.join(f'\n    {cut(c["text"], 220)}' for c in r['notes'] if kinds is None or c['kind'] in kinds)
    if d['old_format']: out.append(f'no units such as "- [ ] U1 goal", {count(d["loose_items"], "open item")}: older format, see list')
    for e in d['errors'][:CAP]: out.append(f'error, line {e["line"]}: {e["message"]}')
    if len(d['errors']) > CAP: out.append(f'... {len(d["errors"]) - CAP} more errors: see check')
    group('in progress', d['in_progress'], lambda r: f'{r["id"]} {cut(r["title"])} (since {r["since"] or "unknown"}' + (f', {age(hours(r["since"]))}' if r['since'] else '') + ')')
    group('can start now', d['executable'], lambda r: f'{r["id"]} {cut(r["title"])}' + notes(r))
    if len(d['executable']) > 1:
        out.append('can run together: ' + more(d['batches'][0], 20) if len(d['batches'][0]) > 1 else 'none of these can run together')
        out += [f'  not together: {p["a"]}, {p["b"]} (share {more(p["share"], 3)})' for p in d['pairs'][:8]]
        if len(d['pairs']) > 8: out.append(f'  ... {len(d["pairs"]) - 8} more pairs')
    wait = lambda w: f'{w["id"]} [{w["state"]}]' + (f' (done in {more(w["done_in"], 2)})' if w['done_in'] else '')
    group('waiting for other units', d['waiting_dependencies'], lambda r: f'{r["id"]} waits for ' + more([wait(w) for w in r['waits_for']]) +
          (f'; then the Stop of session {", ".join(str(s["session"]) for s in r["stops"])}' if r['stops'] else '') + notes(r, plans.STOPS))
    stops = {s['session']: s for k in ('waiting_dependencies', 'waiting_approval') for r in d[k] for s in r['stops']}
    group('waiting for approval', d['waiting_approval'], lambda r: f'{r["id"]} waits for the Stop of session {", ".join(str(s["session"]) for s in r["stops"])}' + notes(r, plans.STOPS))
    for s in stops.values(): out.append(f'Stop of session {s["session"]}, line {s["line"]}' + (', all done, only the approval is missing' if s['closed'] else ', units still open') + f': {s["text"] or "(no text)"}')
    group('blocked', d['blocked'], lambda r: f'{r["id"]} ' + '; '.join(cut(c['text'], 220) for c in r['reasons'][:3]) + (f'; {len(r["reasons"]) - 3} more reasons' if len(r['reasons']) > 3 else ''))
    for c in d['other_copies'][:4]: out.append(f'the copy in {c["tree"]} has other states for {more(c["units"])}: see doctor')
    if len(d['other_copies']) > 4: out.append(f'... {len(d["other_copies"]) - 4} more copies differ')
    if not d['old_format']:
        if d['loose_items']: out.append(f'{count(d["loose_items"], "open item")} without an id, not in any group: see list')
        if not any(d[k] for k in ('in_progress', 'executable', 'waiting_dependencies', 'waiting_approval', 'blocked')): out.append('no open unit')
    return '\n'.join(out)


# ---- doctor

def last_commits(tree, names):
    """{name: time of the last commit that touched it}, with one call for up to 100 names."""
    out = {}; names = sorted(names)
    for k in range(0, len(names), 100):
        stamp = 0
        for l in plans.git(tree, '-c', 'core.quotepath=off', 'log', '--format=%x01%ct', '--name-only', '--', *names[k:k + 100]).splitlines():
            if l.startswith('\x01'): stamp = int(l[1:])
            elif l: out.setdefault(l, stamp)
    return out


def unknown_commits(tree, shas):
    shas = sorted(shas)
    if not shas: return set()
    r = subprocess.run(['git', '-C', str(tree), 'cat-file', '--batch-check'], input=''.join(f'{s}^{{commit}}\n' for s in shas), capture_output=True, text=True, encoding='utf-8', errors='replace')
    return {s for s, l in zip(shas, r.stdout.splitlines()) if l.endswith(' missing')} if r.returncode == 0 else set()


def deleted(tree, names):
    """Those of the names that Git saw being deleted in the last year."""
    out = set(); names = sorted(names)
    for k in range(0, len(names), 100):
        gone = plans.git(tree, '-c', 'core.quotepath=off', 'log', '--since=1 year ago', '--no-renames', '--diff-filter=D', '--name-only', '--format=', '--', *(':(literal)' + n for n in names[k:k + 100])).splitlines()
        out |= {n for n in names[k:k + 100] if any(x == n or x.startswith(n + '/') for x in gone)}
    return out


def listed(u, tree):
    """The unit's files that are plain paths inside the tree."""
    return [p for p in parse.paths(u.text, tree, fold=False) or [] if re.search(r'[./]', p) and not re.search(r'[*?{}<>|":]|^[~/]|^\.\.(/|$)|\.\.\.', p)]


def differences(copies):
    """[{unit, states: {tree: state}, files: {tree: [...]}}] for the units that are not the same in every copy; files only when they differ."""
    seen = {t: {u.id: u for u in reversed(p.units)} for t, p in copies.items()}; out = []
    for i in dict.fromkeys(u.id for p in copies.values() for u in p.units):
        has = {t: us.get(i) for t, us in seen.items()}
        state = {t.as_posix(): None if u is None else u.state + (f' {u.time}' if u.state == '~' and u.time else '') for t, u in has.items()}
        files = {t.as_posix(): sorted(parse.paths(u.text, t) or []) for t, u in has.items() if u}
        other = len({tuple(f) for f in files.values()}) > 1
        if len(set(state.values())) > 1 or other: out.append(dict(unit=i, states=state, files=files if other else None))
    return out


def tell_difference(d):
    by = collections.defaultdict(list)
    for t, s in d['states'].items(): by['absent' if s is None else f'[{s}]'].append(t)
    text = '; '.join(f'{s} in {more(ts, 3)}' for s, ts in by.items()) if len(by) > 1 else ''
    return f'{d["unit"]}: ' + text + ('; ' if text and d['files'] else '') + ('files: ' + '; '.join(f'{more(f, 4) or "none"} in {t}' for t, f in list(d['files'].items())[:3]) if d['files'] else '')


def doctor(folder, want):
    top, here, every = plans.snapshot(folder); found = []
    if want is None: names = [n for n in dict.fromkeys(n for n, _, _ in every) if any(m == n and s is not None and plans.has_work(n, s) for m, _, s in every)]; home = home_of(folder, here, every, names)
    else: n, t = choose(folder, want, here, every); names = [n]; home = {n: t}
    parsed = {(n, t): parse.parse(s) for n, t, s in every if s is not None and n in home}; text = {(n, t): s for n, t, s in every}
    main = {n: parsed[n, home[n]] for n in names}; rows = []; trees = functools.lru_cache(None)(lambda t: evidence.Tree(t, top)); changes = functools.lru_cache(None)(lambda t: plans.changes(t) if top else [])
    def add(severity, code, message, plan=None, tree=None, line=None, unit=None, next=None, details=None):
        found.append(dict(severity=severity, code=code, plan=plan, tree=tree and tree.as_posix(), line=line, unit=unit, message=message, next=next, details=details))

    lost = [l[9:] for l in plans.git(folder, 'worktree', 'list', '--porcelain').splitlines() if l.startswith('worktree ') and not os.path.isdir(l[9:])] if top else []
    for t in lost: add('warning', 'missing_tree', f'Git still lists the worktree {t}, whose folder does not exist; a plan copy there is gone', next='git worktree prune')
    for n, t, s in every:
        if s is None and (want is None or n in home): add('warning', 'unreadable', 'cannot read this copy', n, t)

    for n, plan in main.items():
        tree = home[n]; old = not plan.units; todo = [u for u in plan.units if u.state != 'x']; loose = loose_items(plan, text[n, tree])
        rows.append(dict(plan=n, tree=tree.as_posix(), units=len(plan.units), open=len(todo), old_format=old))
        if not old:
            notes = []
            for l, kind, x in parse.problems(plan, tree, pairs=False):
                if kind == 'error': add('error', 'structure', x, n, tree, l)
                else: notes.append((l, x))
            if notes: add('warning', 'format', count(len(notes), 'warning') + ' in the plan text: ' + '; '.join(f'line {l}: {cut(x, 110)}' for l, x in notes[:3]) + (f'; {len(notes) - 3} more' if len(notes) > 3 else ''), n, tree, notes[0][0],
                          next=f'check {n}', details=[dict(line=l, message=x) for l, x in notes])
            if not todo and loose: add('warning', 'only_loose_items', f'every unit is done, but {count(len(loose), "item")} without an id still open: {cut(loose[0][1], 60)}', n, tree, loose[0][0], next='close or remove them')
            elif not todo and plans.HOME.search(n) and plans.NEXT.search(text[n, tree]):
                m = plans.NEXT.search(text[n, tree]); add('info', 'only_loose_items', f'every unit is done, but the plan still says what comes next: {cut(m[1], 60)}', n, tree, text[n, tree].count('\n', 0, m.start(1)) + 1)
        copies = {t: p for (m, t), p in parsed.items() if m == n}
        if len({text[n, t] for t in copies}) > 1:
            diff = differences(copies); line = next((u.line for u in plan.units if diff and u.id == diff[0]['unit']), None)
            if diff: add('warning', 'copies_differ', f'{count(len(diff), "unit")} not the same in {len(copies)} copies. ' + ' | '.join(tell_difference(d) for d in diff[:5]) + (f' | {len(diff) - 5} more' if len(diff) > 5 else ''),
                         n, tree, line, next='bring the copies together (merge the branches or keep the right text)', details=diff)
            else: add('info', 'copies_differ', f'the {len(copies)} copies differ in text, ' + ('not in units' if not old else 'and the older format does not say in which units') + ': ' + more([t.as_posix() for t in copies], 4), n, tree)

        if old: continue
        proofs(add, n, tree, plan, trees)
        missing = {u.line: [p for p in listed(u, tree) if not any((t / p).exists() for t in copies)] for u in plan.units}
        gone = deleted(tree, {p for u in todo for p in missing[u.line]}) if top else set()
        for what, severity, us in (('open', 'warning', todo), ('done', 'info', [u for u in plan.units if u.state == 'x'])):
            bad = [(u, p) for u in us for p in missing[u.line] if what == 'done' or p in gone]
            if bad: add(severity, 'missing_files', f'files of {what} units that ' + ('were deleted from the repository: ' if what == 'open' else 'do not exist: ') + more([f'{p} ({u.id})' for u, p in bad]), n, tree, bad[0][0].line, bad[0][0].id,
                        'correct "files:" if they moved' if what == 'open' else None, [dict(unit=u.id, file=p) for u, p in bad])

    if top:
        bases = {(n, u.id): u for n, p in main.items() for u in p.units if u.state != 'x' and u.base and re.fullmatch('[0-9a-fA-F]{4,64}', u.base)}; unknown = unknown_commits(here, {u.base for u in bases.values()})
        for (n, i), u in bases.items():
            if u.base in unknown: add('warning', 'unknown_base', f'{i} started from commit {u.base}, which this repository does not have', n, home[n], u.line, i)
        stale(add, home, main, text, parsed, here, changes)
    started(add, every, here, home, changes, lost)
    rank = ('error', 'warning', 'info'); found.sort(key=lambda f: (rank.index(f['severity']), f['plan'] or '', f['line'] or 0))
    return dict(format=FORMAT, command='doctor', plans=rows, counts={k: sum(f['severity'] == k for f in found) for k in rank}, findings=found)


def proofs(add, n, tree, plan, trees):
    done = [u for u in plan.units if u.state == 'x']; recorded = {u.id for u in plan.units if evidence.recorded(u)}
    if not recorded: return
    units = {u.id: u for u in reversed(plan.units)}; bare = []
    for u in done:
        if u.id not in recorded: bare.append(u); continue
        v = evidence.judge(trees(tree), n, units, u)
        if v['status'] != 'valid': add('warning', 'evidence_' + v['status'], f'{u.id} is [x] but its evidence ' + ('is stale: ' if v['status'] == 'stale' else 'is a failure: ') + v['why'], n, tree, u.line, u.id,
                                       f'verify {n} {u.id}', dict(record=v['record'], changed=v['changed']))
    if bare: add('info', 'no_evidence', f'{count(len(bare), "[x] unit")} without evidence: ' + more([u.id for u in bare], 12), n, tree, bare[0].line)


def stale(add, home, main, text, parsed, here, changes):
    """Plans with open work that stood still while the repository moved on, in every copy."""
    now = time.time(); limit = STALE_DAYS * 86400; commits = functools.lru_cache(None)(lambda t: last_commits(t, [n for n, u in parsed if u == t]))
    head = int(plans.git(here, 'log', '-1', '--format=%ct').strip() or 0)
    def touched(n, t): return (t / n).stat().st_mtime if n in changes(t) or n not in commits(t) else commits(t)[n]
    for n in main:
        if not plans.has_work(n, text[n, home[n]]): continue
        last = touched(n, home[n])
        if now - last < limit or head - last < limit: continue
        last = max(touched(m, t) for m, t in parsed if m == n)
        if now - last < limit or head - last < limit: continue
        k = plans.git(here, 'rev-list', '--count', f'--since={int(last) + 1}', 'HEAD').strip()
        add('warning', 'unchanged', f'open work, but the plan has not changed for {(now - last) / 86400:.0f} days, with {k} commits in the repository since', n, home[n], next='ask the user whether it is still wanted')


def started(add, every, here, home, changes, lost):
    """Facts about each [~]. Nothing here can tell whether the chat that made it is alive."""
    taken = plans.reservations([(m, t, parse.boxes(s)) for m, t, s in every if s is not None], here); units = []
    full = {(m, t): s for m, t, s in every}
    for k, t, x, lines, trees in taken:
        if not k[1].startswith('U') or not plans.uid(x): continue  # an older format
        files = sorted({p for y in lines for p in parse.paths(y, t) or []}); stamp = plans.STAMP.search(x); n = k[0]; i = plans.uid(x)
        line = next((l for l, m, y in parse.marks(full[n, t]) if m == '~' and y == x), None); uses = parse.resources([u for y in lines for u in parse.field(y, 'uses') or []])
        units.append((n, i, t, line, files, uses, stamp and stamp[2]))
        if n not in home: continue
        h = hours(stamp and stamp[2]); dirty = [p for p in changes(t) if p != n and any(parse.overlap(p.lower(), q) for q in files)]; old = h is not None and h >= OLD_MARK
        state = 'its files are not declared' if not files else f'not committed in its files: {more(dirty, 4)}' if dirty else 'no uncommitted change in its files'
        also = f'; also marked in {more([u.as_posix() for u in trees if u != t], 2)}' if len(trees) > 1 else ''
        add('warning' if old else 'info', 'started', f'{i} started {age(h)} ago in {t.as_posix()}, {state}{also}', n, t, line, i,
            'ask the user whether it is still running; to release it, put it back to [ ]' if old else None, dict(since=stamp and stamp[2], hours=None if h is None else round(h, 1), tree_exists=t.is_dir(), changed_files=dirty, trees=[u.as_posix() for u in trees], missing_trees=lost))
    for j, (n, i, t, line, files, uses, since) in enumerate(units):
        for m, o, t2, line2, files2, uses2, since2 in units[j + 1:]:
            if n not in home and m not in home: continue
            (pn, pi, pt, pl, ps), (qn, qi, qt, qs) = ((n, i, t, line, since), (m, o, t2, since2)) if n in home else ((m, o, t2, line2, since2), (n, i, t, since))
            other = f'{qi} of {qn} ({qs or "no time"}, {qt.as_posix()})'; both = dict(plan=qn, unit=qi, tree=qt.as_posix(), since=qs)
            if (n, i) == (m, o): add('warning', 'started_twice', f'{i} was started twice: {ps or "no time"} in {pt.as_posix()} and {qs or "no time"} in {qt.as_posix()}', pn, pt, pl, pi, 'the user decides which one goes on', both); continue
            need = [uses[w] for w in uses if w in uses2]; same = sorted({max(p, q, key=len) for p in files for q in files2 if parse.overlap(p, q)})
            if need: add('warning', 'in_conflict', f'{pi} and {other} are both started and use {more(need, 3)}', pn, pt, pl, pi, 'let one finish first', {**both, 'share': need})
            if same: add('warning' if t == t2 else 'info', 'in_conflict', f'{pi} and {other} are both started and change {more(same, 4)}' + ('' if t == t2 else ', in different worktrees: to be merged'), pn, pt, pl, pi, 'let one finish first' if t == t2 else None, {**both, 'share': same})


def tell_doctor(d):
    c = d['counts']; units = sum(p['units'] for p in d['plans']); total = f'{count(len(d["plans"]), "plan")}, {count(units, "unit")}'; out = []
    if not d['plans']: total = 'no plan with open work'
    if not c['error'] and not c['warning']: out.append(f'healthy: {total}')
    for f in d['findings'][:FINDINGS]:
        at = (f['plan'] or '') + (f':{f["line"]}' if f['line'] else '')
        out.append(f'{f["severity"]} ' + (at + ' ' if at else '') + cut(f['message'], 700) + (f' -> {f["next"]}' if f['next'] else ''))
    if len(d['findings']) > FINDINGS: out.append(f'... {len(d["findings"]) - FINDINGS} more findings, all in --json')
    if c['error'] or c['warning']: out.append(f'{total}: {count(c["error"], "error")}, {count(c["warning"], "warning")}')
    return '\n'.join(out)


def answer(a, work, tell):
    os.environ['GIT_OPTIONAL_LOCKS'] = '0'  # or git status would refresh .git/index
    try: d = work('.', a.what)
    except Unanswered as e:
        if a.json: print(json.dumps(dict(format=FORMAT, command=a.cmd, error=str(e), plans=e.names), ensure_ascii=False, indent=1))
        else: print(str(e) + (': ' + more(e.names, 12) if e.names else ''))
        return 2
    print(json.dumps(d, ensure_ascii=False, indent=1) if a.json else tell(d)); return 1 if d.get('counts', {}).get('error') else 0


def commands(sub):
    for name, work, tell in (('ready', ready, tell_ready), ('doctor', doctor, tell_doctor)):
        c = sub.add_parser(name); c.add_argument('what', nargs='?'); c.add_argument('--json', action='store_true'); c.set_defaults(go=lambda a, work=work, tell=tell: answer(a, work, tell))
