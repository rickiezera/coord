"""What sessions used, in tokens: the cost command for Claude Code and Codex logs."""
import collections, json, os, pathlib, re, time

LOGS = pathlib.Path(os.environ.get('CLAUDE_CONFIG_DIR') or pathlib.Path.home() / '.claude') / 'projects'
CODEX = pathlib.Path(os.environ.get('CODEX_HOME') or pathlib.Path.home() / '.codex')

FORMAT = 2  # of cost --json
TAG = re.compile(r'coord: (\S.*?) (U\d+)(?: try (\d+))?( fix)?\s*$')
TASK = re.compile(r'u(\d+)(?:_try(\d+))?(_fix)?_([a-z0-9_]+)')  # a Codex task name
KNOWN = ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens', 'output_tokens')
CLASSES = ('input', 'cache_write', 'cache_read', 'output')
NAMES = ('new input', 'cache write', 'cache read', 'output')
TARGET = 150_000  # of an agent's context
Count = collections.Counter


def figures():
    """What a group of logs used. `peak` is the largest context of one call; the rest adds up."""
    return dict(agents=0, calls=0, peak=0, compact=0, tokens=Count(), models=Count())


def add(a, b):
    for k, v in b.items():
        if isinstance(v, Count): a[k].update(v)
        else: a[k] = max(a[k], v) if k == 'peak' else a[k] + v
    return a


def total(fs):
    out = figures()
    for f in fs: add(out, f)
    return out


def text_of(content):
    """The text of a message, without the blocks the tool itself puts in front."""
    if isinstance(content, str): return content
    parts = [x.get('text') for x in content if isinstance(x, dict)] if isinstance(content, list) else []
    return next((t for t in parts if isinstance(t, str) and not t.startswith('<')), '')


def tag(text):
    m = TAG.match(text.split('\n', 1)[0])
    return m and dict(plan=m[1], unit=m[2], attempt=int(m[3]) if m[3] else None if m[4] else 1, fix=bool(m[4]), basis='measured')


def rows(f, *marks):
    """The JSON objects of the lines with one of the marks; None for a broken line (the last one may still be being written)."""
    try:
        with open(f, 'rb') as o:
            for l in o:
                if not any(k in l for k in marks): continue
                try: j = json.loads(l)
                except ValueError: j = None
                if isinstance(j, dict): yield j
                elif l.endswith(b'\n'): yield None
    except OSError: yield None


def claude_unit(f):
    """The unit an agent worked on: from its brief, or else, as an estimate, from the description of the call that started it."""
    first = next((j for j in rows(f, b'"user"') if j and j.get('type') == 'user'), {}); m = first.get('message')
    t = tag(text_of(m.get('content') if isinstance(m, dict) else ''))
    if t: return t
    try: d = json.loads(f.with_suffix('.meta.json').read_text(encoding='utf-8')).get('description')
    except (OSError, ValueError, AttributeError): d = None
    m = re.match(r'(U\d+)\b', d) if isinstance(d, str) else None; n = m and re.search(r'\btry (\d+)\b', d)
    return m and dict(plan=None, unit=m[1], attempt=int(n[1]) if n else 1, fix=False, basis='estimated')


def slug(s):
    """A plan name as a Codex task name can carry it."""
    return re.sub(r'[^a-z0-9]+', '_', s.lower()).strip('_')


def codex_unit(f):
    """The unit of a Codex agent: from its task name, since Codex encrypts the brief, or from a readable `coord:` line."""
    for j in rows(f, b'"session_meta"', b'"response_item"'):
        p = (j or {}).get('payload')
        if not isinstance(p, dict): continue
        if j.get('type') == 'session_meta':
            m = TASK.fullmatch(str(p.get('agent_path') or '').rsplit('/', 1)[-1])
            if m: return dict(plan=m[4], unit=f'U{m[1]}', attempt=int(m[2]) if m[2] else None if m[3] else 1, fix=bool(m[3]), basis='measured')
            continue
        if p.get('type') not in ('message', 'additional_tools') or p.get('role') == 'assistant': return None  # the agent started to work
        t = p.get('role') == 'user' and tag(text_of(p.get('content')))
        if t: return t


FLAT = {}


def flat(folder):
    """Agents logged next to the sessions (agent-*.jsonl), by the session that started them."""
    if folder not in FLAT:
        FLAT[folder] = collections.defaultdict(list)
        for f in sorted(folder.glob('agent-*.jsonl')):
            sid = next((j['sessionId'] for j in rows(f, b'"sessionId"') if j and isinstance(j.get('sessionId'), str)), None)
            if sid and sid != f.stem: FLAT[folder][sid].append(f)
    return FLAT[folder]


def agents_of(main):
    subs = [f for f in sorted((main.with_suffix('') / 'subagents').glob('**/*.jsonl')) if f.name != 'journal.jsonl']
    return subs + [f for f in flat(main.parent)[main.stem] if f.name not in {x.name for x in subs}]


def read(f, warn, seen=None, main=False):
    """One Claude log. A message is written several times; only its largest usage counts. `seen`: messages counted in another log."""
    out = dict(fig=figures(), coord=False, copied=False); use = {}; cuts = set(); blind = 0
    with open(f, 'rb') as o:
        for l in o:
            if main and b'<command-name>/coord' in l and b'"user"' in l: out['coord'] = True
            if b'"usage"' not in l and b'compact_boundary' not in l: blind += b'"type":"assistant"' in l; continue
            try: j = json.loads(l)
            except ValueError:
                if l.endswith(b'\n'): warn['log lines are not JSON objects'] += 1
                continue
            if not isinstance(j, dict): warn['log lines are not JSON objects'] += 1; continue
            if j.get('subtype') == 'compact_boundary': cuts.add(j.get('uuid')); continue
            if j.get('type') != 'assistant': continue
            if main and j.get('isSidechain'): warn['agent lines inside a main log are not counted'] += 1; continue
            m = j.get('message'); u = m.get('usage') if isinstance(m, dict) else None
            if not isinstance(u, dict) or not any(isinstance(u.get(k), int) for k in KNOWN): blind += 1; continue
            for k, v in u.items():
                if k.endswith('_tokens') and k not in KNOWN and isinstance(v, int) and v: warn[f'usage entries have an unknown field {k}, not counted'] += 1
            if any(u.get(k) is not None and not isinstance(u[k], int) for k in KNOWN): warn['usage entries have a value that is not a number, taken as 0'] += 1
            u = {**u, **{k: u.get(k) if isinstance(u.get(k), int) else 0 for k in KNOWN}}; i = m.get('id')
            if not i: warn['messages have no id and may be counted twice'] += 1; i = j.get('requestId') or j.get('uuid') or len(use)
            if i not in use or u['output_tokens'] >= use[i][1]['output_tokens']: use[i] = (str(m.get('model') or 'unnamed model'), u)
    if blind: warn['assistant lines have no usage in a known format, not counted'] += blind
    if not use: warn['log files have no usage recognised'] += 1
    if seen is not None:
        n = len(use); use = {i: x for i, x in use.items() if i not in seen}; seen.update(use); out['copied'] = n > 0 and not use
    fig = out['fig']; fig['compact'] = len(cuts)
    for model, u in use.values():
        inp, w, hit, o = (u[k] for k in KNOWN); size = inp + w + hit
        if not size + o and model.startswith('<'): continue  # <synthetic> and the like
        fig['calls'] += 1; fig['models'][model] += 1; fig['tokens'].update(dict(zip(CLASSES, (inp, w, hit, o)))); fig['peak'] = max(fig['peak'], size)
    return out


def measure(main, seen=None):
    """One session with its agents."""
    main = pathlib.Path(main); out = dict(warn=Count(), subs=[])
    if main.exists(): m = read(main, out['warn'], seen, True)
    else: m = dict(fig=figures(), coord=False); out['warn']['sessions have agents but no main log'] += 1
    out.update(main=m['fig'], coord=m['coord'])
    for f in agents_of(main):
        try: r = read(f, out['warn'], seen)
        except OSError: out['warn']['agent logs could not be read'] += 1; continue
        if r['copied']: continue
        r['fig']['agents'] = 1; out['subs'].append((f, r['fig']))
    out['agents'] = total(x for _, x in out['subs']); out['all'] = total((out['main'], out['agents']))
    return out


def short(n): return f'{n / 1e6:.1f}M' if n >= 999_500 else f'{n / 1e3:.0f}k' if n >= 1000 else str(n)


def classes(t, skip=()): return ', '.join(f'{n} {short(t[k])}' for k, n in zip(CLASSES, NAMES) if k not in skip)


def over(peak): return f' (over {short(TARGET)})' if peak > TARGET else ''


def line(main, agents, codex=False):
    t = total((main, agents)); n = lambda f: sum(f['tokens'].values())
    skip = ('cache_write',) if codex and not t['tokens']['cache_write'] else ()  # Codex logs have no such figure
    return (f"{n(t):,} tokens (main {n(main):,}, agents {n(agents):,}); {agents['agents']} agents; {classes(t['tokens'], skip)}; "
            f"calls {main['calls']}+{agents['calls']}; peak context main {short(main['peak'])}, agents {short(agents['peak'])}{over(agents['peak'])}; compactions {t['compact']}")


def codex_index(warn):
    """Every Codex thread: id -> root chat, file, folder, whether it is an automatic approval review."""
    metas = {}
    for f in sorted([*CODEX.glob('sessions/**/rollout-*.jsonl'), *CODEX.glob('archived_sessions/rollout-*.jsonl')]):
        try:
            with open(f, encoding='utf-8', errors='replace') as o: p = json.loads(o.readline()).get('payload') or {}
            metas[p['id']] = (p.get('session_id') or p['id'], f, p.get('cwd') or '', p.get('thread_source') == 'guardian_review')
        except (OSError, ValueError, AttributeError, KeyError, TypeError): warn['Codex logs have no recognisable header, not counted'] += 1
    return metas


def codex_read(f, warn):
    """One Codex chat; its counter is cumulative, and each step up is a call."""
    out = figures(); best = {}; last = 0
    for j in rows(f, b'"token_count"', b'"turn_context"', b'"compacted"'):
        if j is None: warn['log lines are not JSON objects'] += 1; continue
        if j.get('type') == 'compacted': out['compact'] += 1; continue
        p = j.get('payload')
        if not isinstance(p, dict): continue
        if j.get('type') == 'turn_context': out['models'][str(p.get('model') or 'unnamed model')] += 1; continue
        if p.get('type') != 'token_count' or not p.get('info'): continue
        info = p['info'] if isinstance(p['info'], dict) else {}; u = info.get('total_token_usage')
        if not isinstance(u, dict) or not isinstance(u.get('total_tokens'), int): warn['Codex token counts are in an unknown format, not counted'] += 1; continue
        n = u['total_tokens']
        if n < last: warn['Codex counters went backwards: the largest value is used, the total may be low'] += 1
        out['calls'] += n > last; last = n
        if n >= best.get('total_tokens', 0): best = u
        one = info.get('last_token_usage'); size = one.get('input_tokens') if isinstance(one, dict) else None
        if isinstance(size, int): out['peak'] = max(out['peak'], size)
    if not best: warn['Codex chats have no token count'] += 1
    g = lambda k: best.get(k) if isinstance(best.get(k), int) else 0
    hit, w = g('cached_input_tokens'), g('cache_write_input_tokens')
    out['tokens'].update(dict(zip(CLASSES, (max(g('input_tokens') - hit - w, 0), w, hit, g('output_tokens')))))
    odd = abs(g('total_tokens') - sum(out['tokens'].values()))
    if odd: warn['tokens differ between a Codex total and its classes: the classes are counted'] += odd
    return out


def codex_chat(root, metas, warn):
    """(figures of the main chat, [(file, figures)] of its agents)"""
    main, subs = figures(), []
    for i, (r, f, _, review) in metas.items():
        if r != root: continue
        fig = codex_read(f, warn)
        if i == root: add(main, fig)
        elif review: add(main, fig); warn['Codex automatic approval reviews are not agents: their tokens are counted in main (coordinator)'] += 1
        else: fig['agents'] = 1; subs.append((f, fig))
    return main, subs


def entries(source, session, subs, units):
    """One entry per agent. An estimated unit belongs to the plan of the session's tags when they name only one."""
    plans = {u['plan'] for u in units.values() if u and u['plan']}; out = []
    for f, fig in subs:
        u = dict(units.get(f) or dict(plan=None, unit=None, attempt=None, fix=False, basis='measured'))
        if u['unit'] and not u['plan'] and len(plans) == 1: u['plan'] = next(iter(plans))
        out.append(dict(u, id=f.stem, source=source, session=session, fig=fig))
    return out


def report(scope, coordinator, agents, warn):
    """The structure behind --json and the detailed text."""
    def group(es, **more):
        return dict(more, basis='estimated' if any(e['basis'] == 'estimated' for e in es) else 'measured', **public(total(e['fig'] for e in es)))
    def public(f):
        t = {k: f['tokens'][k] for k in CLASSES}; t['total'] = sum(t.values())
        return dict(agents=f['agents'], calls=f['calls'], tokens=t, peak_context=f['peak'], compactions=f['compact'], models=sorted(f['models']))
    by = collections.defaultdict(list)
    for e in agents:
        if e['unit']: by[e['plan'] or '', e['unit']].append(e)
    units = []
    for (plan, unit), es in sorted(by.items(), key=lambda x: (x[0][0], int(x[0][1][1:]))):
        tries = collections.defaultdict(list)
        for e in es: tries[e['attempt'] or 0, e['fix']].append(e)
        if sum(e['basis'] == 'estimated' for e in tries.get((1, False), [])) > 1: warn[f'agents of {unit} do not say which try they are, so rework may be missing'] += len(tries[1, False])
        units.append(group(es, plan=plan or None, unit=unit, tries=[group(x, attempt=n or None, fix=fix, executors=[group([e], id=e['id'], source=e['source'], session=e['session']) for e in x])
                                                                   for (n, fix), x in sorted(tries.items(), key=lambda t: (t[0][0] or 1e9, t[0][1]))]))
    again = [e for e in agents if e['unit'] and (e['fix'] or e['attempt'] != 1)]; rest = [e for e in agents if not e['unit']]
    return dict(format=FORMAT, scope=scope, total=dict(basis='measured', **public(total([coordinator, *(e['fig'] for e in agents)]))),
                coordinator=dict(basis='measured', **public(coordinator)), units=units, rework=group(again), unattributed=group(rest), warnings=warnings(warn))


def warnings(warn): return [f'{n} {k}' for k, n in sorted(warn.items())]


def compact(t): return '/'.join(short(t[k]) for k in CLASSES)


def spent(g): return f"{short(g['tokens']['total'])} tokens ({compact(g['tokens'])})"


def peak(g): return short(g['peak_context']) + ('!' if g['peak_context'] > TARGET else '')


def details(d):
    """The lines after the summary; short, since an agent pays to read them."""
    us, many = d['units'], len({u['plan'] for u in d['units']}) > 1; out = []
    if us:
        out.append('unit | tries | agents | tokens | new input/cache write/cache read/output | peak context | models')
        for u in us:
            name = (f"{u['plan'] or '?'} " if many else '') + u['unit'] + ('~' if u['basis'] == 'estimated' else '')
            tries = '+'.join((str(t['attempt'] or '') + (' fix' if t['fix'] else '')).strip() for t in u['tries'])
            out.append(f"{name} | {tries} | {u['agents']} | {short(u['tokens']['total'])} | {compact(u['tokens'])} | {peak(u)} | {', '.join(m.replace('claude-', '') for m in u['models'])}")
        r = d['rework']; out.append('rework (after the first try): ' + (f"{r['agents']} agents, {spent(r)}" + (' (estimated)' if r['basis'] == 'estimated' else '') if r['agents'] else 'none recorded'))
    if d['unattributed']['agents']: out.append(f"unattributed: {d['unattributed']['agents']} agents, {spent(d['unattributed'])}")
    out.append(f"coordinator: {spent(d['coordinator'])} (measured, whole chat; not split per unit)")
    if any(u['basis'] == 'estimated' for u in us): out.append("~ estimated: the unit comes from the agent's description, not from a `coord:` line in its brief; the tokens are measured")
    if any(u['peak_context'] > TARGET for u in us): out.append(f'! an agent went over the {short(TARGET)} context target')
    return out


def show(d, first, a, detailed=True):
    if a.json: print(json.dumps(d, indent=1)); return
    print('\n'.join([first, *(details(d) if detailed else []), *(f'warning: {w}' for w in d['warnings'])]))


def one_codex(sid, a):
    warn = Count(); metas = codex_index(warn); root = next((r for i, (r, *_) in metas.items() if i.startswith(sid)), None)
    if not root: return False
    main, subs = codex_chat(root, metas, warn); es = entries('codex', root, subs, {f: codex_unit(f) for f, _ in subs})
    show(report(dict(source='codex', session=root), main, es, warn), line(main, total(x for _, x in subs), True), a, any(e['unit'] for e in es)); return True


def one_claude(f, a):
    m = measure(f); es = entries('claude', f.stem, m['subs'], {x: claude_unit(x) for x, _ in m['subs']})
    show(report(dict(source='claude', session=f.stem), m['main'], es, m['warn']), line(m['main'], m['agents']), a, m['coord'] or any(e['unit'] for e in es))


def folder_name(path): return re.sub(r'[^A-Za-z0-9]', '-', path)


def recent(f, a):
    try: return not a.days or f.stat().st_mtime >= time.time() - a.days * 86400
    except OSError: return True


def asked(main):
    """The arguments of the /coord commands typed in a session."""
    out = []
    if not main.exists(): return out
    for j in rows(main, b'<command-name>/coord'):
        m = (j or {}).get('message'); t = m.get('content') if isinstance(m, dict) else ''; t = t if isinstance(t, str) else ''
        if (j or {}).get('type') == 'user' and '<command-name>/coord' in t: out += re.findall(r'<command-args>([^<]*)', t)
    return out


def plan_cost(a):
    """A plan over every chat. Only the start of each agent's log is read to find the chats; only those are measured."""
    want = slug(a.plan); warn = Count(); claude, mains = {}, set()
    for d in LOGS.glob('*'):
        if not d.is_dir() or a.project.lower() not in d.name.lower(): continue
        mains |= {d / f'{s.parent.name}.jsonl' for s in d.glob('*/subagents')} | {d / f'{s}.jsonl' for s in flat(d)}
    for m in mains:
        if recent(m, a): claude[m] = {f: claude_unit(f) for f in agents_of(m)}
    metas = codex_index(warn); codex = collections.defaultdict(dict)
    for i, (r, f, cwd, review) in metas.items():
        if i != r and not review and a.project.lower() in folder_name(cwd).lower() and recent(f, a): codex[r][f] = codex_unit(f)
    tags = lambda us: {slug(u['plan']) for u in us.values() if u and u['plan']}
    names = {p for us in (*claude.values(), *codex.values()) for p in tags(us) if want in p}; exact = {p for p in names if p == want}; names = exact or names
    if len(names) > 1: raise SystemExit(f"several plans match: {', '.join(sorted(names))}")
    name = next(iter(names), want); label = a.plan if slug(a.plan) == name else name; main, es, seen, chats, places = figures(), [], set(), Count(), set()
    def take(source, session, fig, subs, units, place):
        others = tags(units) - {name}; got = entries(source, session, subs, units); mine = [e for e in got if not e['unit'] or slug(e['plan'] or '') == name or not e['plan'] and not others]
        for e in mine: e['plan'] = label if e['unit'] else None
        if others: warn[f"chats also ran {', '.join(sorted(others))}: their coordinator and unattributed agents are counted whole"] += 1
        add(main, fig); es.extend(mine); chats[source] += 1; places.add(place)
    for m, us in sorted(claude.items(), key=lambda x: (x[0].stat().st_mtime if x[0].exists() else 0, str(x[0]))):  # a resumed chat repeats the messages of the older one
        if name not in tags(us) and (tags(us) or not any(us.values()) or not any(name.lower() in x.lower() for x in asked(m))): continue
        r = measure(m, seen); warn.update(r['warn']); take('claude', m.stem, r['main'], r['subs'], us, m.parent.name)
    for root, us in codex.items():
        if name not in tags(us): continue
        fig, subs = codex_chat(root, metas, warn); units = {f: us.get(f) or codex_unit(f) for f, _ in subs}; take('codex', root, fig, subs, units, folder_name(metas[root][2]) if root in metas else '')
    if not chats: raise SystemExit(f'no agent of a plan matching "{a.plan}" in the logs')
    if len(places) > 1: warn['project folders have this plan name; if they are different plans, use --project'] += len(places)
    d = report(dict(source='all', plan=label, chats=dict(chats)), main, es, warn)
    show(d, f"plan {label}: {d['total']['tokens']['total']:,} tokens ({classes(d['total']['tokens'])}); chats: {', '.join(f'{n} {k}' for k, n in chats.items())}", a)


def compare(a):
    groups = {True: [], False: []}; warn = Count()
    for f in LOGS.glob('*/*.jsonl'):
        if f.name.startswith('agent-') or not recent(f, a) or a.project.lower() not in f.parent.name.lower(): continue
        m = measure(f); warn.update(m['warn'])
        if m['main']['calls'] > 5: groups[m['coord']].append((f, m))
    out = []
    for k, name in ((True, 'with /coord'), (False, 'without')):
        g = groups[k]; s = total(m['all'] for _, m in g); n = s['calls']; t = sum(s['tokens'].values())
        out.append(dict(coord=k, basis='measured', sessions=len(g), calls=n, tokens={x: s['tokens'][x] for x in CLASSES}, compactions=s['compact']))
        if not a.json: print(f'{name}: {len(g)} sessions' + (f", {n} calls, {t:,} tokens ({classes(s['tokens'])}), {short(round(t / n))} per call, {short(round(t / len(g)))} per session, {s['compact']} compactions" if n else ''))
    if a.json: print(json.dumps(dict(format=FORMAT, scope=dict(source='claude', days=a.days), groups=out, warnings=warnings(warn)), indent=1)); return
    for f, m in sorted(groups[True], key=lambda x: -sum(x[1]['all']['tokens'].values()))[:12]: print(f"  {f.parent.name[-28:]}/{f.stem[:8]}: {line(m['main'], m['agents'])}")
    print('Compare tokens per closed unit of similar work (plan log), not tokens per call: this does not compare equivalent work, and smaller calls can still mean more calls.')
    for w in warnings(warn): print('warning:', w)


def cost(a):
    if a.plan and a.what: raise SystemExit('give a session id or --plan, not both')
    if a.plan: return plan_cost(a)
    if a.days: return compare(a)
    here = os.environ.get('CODEX_THREAD_ID')
    if here and one_codex(a.what or here, a): return
    sid = a.what or os.environ.get('CLAUDE_CODE_SESSION_ID') or ''; fs = list(LOGS.glob(f'*/{sid}*.jsonl')) if sid else []
    if not fs and a.what and not here and one_codex(a.what, a): return
    if not fs: raise SystemExit('session not found; pass its id')
    one_claude(max(fs, key=lambda f: f.stat().st_size), a)


def commands(sub):
    c = sub.add_parser('cost'); c.add_argument('what', nargs='?'); c.add_argument('--days', type=float); c.add_argument('--project', default='')
    c.add_argument('--plan'); c.add_argument('--json', action='store_true'); c.set_defaults(go=cost)
