"""What sessions cost: the price table, and the cost command for Claude Code and Codex logs."""
import collections, json, os, pathlib, re, time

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


PRICED = '2026-12-31'
LOGS = pathlib.Path(os.environ.get('CLAUDE_CONFIG_DIR') or pathlib.Path.home() / '.claude') / 'projects'
CODEX = pathlib.Path(os.environ.get('CODEX_HOME') or pathlib.Path.home() / '.codex')

FORMAT = 1  # of cost --json
TAG = re.compile(r'coord: (\S.*?) (U\d+)(?: try (\d+))?( fix)?\s*$')
KNOWN = ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens', 'output_tokens')
CLASSES = ('input', 'cache_write', 'cache_read', 'output')
Count = collections.Counter


def figures():
    """What a group of logs consumed. `unpriced` holds the tokens, by model, that the US$ leaves out."""
    return dict(agents=0, calls=0, tokens=Count(), usd=0.0, models=Count(), unpriced=Count())


def add(a, b):
    for k, v in b.items(): a[k] = a[k] + v if not isinstance(v, Count) else Count({x: a[k][x] + v[x] for x in {*a[k], *v}})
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


def codex_unit(f):
    for j in rows(f, b'"response_item"'):
        p = (j or {}).get('payload')
        if not isinstance(p, dict): continue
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
    out = dict(fig=figures(), kinds=Count(), peak=0, compact=0, coord=False, copied=False); use = {}; cuts = set(); blind = 0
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
    out['compact'] = len(cuts); fig = out['fig']
    for model, u in use.values():
        inp, w, hit, o = (u[k] for k in KNOWN); size = inp + w + hit; p = price(model, size)
        if not size + o and not p: continue  # <synthetic> and the like
        fig['calls'] += 1; fig['models'][model] += 1; fig['tokens'].update(dict(zip(CLASSES, (inp, w, hit, o)))); out['peak'] = max(out['peak'], size)
        if not p: fig['unpriced'][model] += size + o; warn[f'calls of {model} have no known price: tokens counted, US$ incomplete'] += 1; continue
        if not re.search(r'(fable|opus|sonnet|haiku)-[45]\b', model): warn[f'calls of {model} are priced as the newest known model of its family'] += 1
        w5 = (u.get('cache_creation') or {}).get('ephemeral_5m_input_tokens') or 0 if isinstance(u.get('cache_creation'), (dict, type(None))) else 0
        v = dict(input=inp * p[0], output=o * p[1], write=(w - w5) * p[2] + w5 * p[3], read=hit * p[4])
        for k, x in v.items(): out['kinds'][k] += x / 1e6
        fig['usd'] += sum(v.values()) / 1e6
    return out


def measure(main, seen=None):
    """One session with its agents."""
    main = pathlib.Path(main); out = dict(warn=Count(), subs=[], kinds=Count(), agent_peak=0)
    if main.exists(): m = read(main, out['warn'], seen, True)
    else: m = dict(fig=figures(), kinds={}, peak=0, compact=0, coord=False); out['warn']['sessions have agents but no main log'] += 1
    out.update(main=m['fig'], peak=m['peak'], compact=m['compact'], coord=m['coord']); out['kinds'].update(m['kinds'])
    for f in agents_of(main):
        try: r = read(f, out['warn'], seen)
        except OSError: out['warn']['agent logs could not be read'] += 1; continue
        if r['copied']: continue
        r['fig']['agents'] = 1; out['subs'].append((f, r['fig'])); out['kinds'].update(r['kinds'])
        out['agent_peak'] = max(out['agent_peak'], r['peak']); out['compact'] += r['compact']
    out['agents'] = total(x for _, x in out['subs']); out['all'] = total((out['main'], out['agents']))
    return out


def line(m):
    a, b, t = m['main'], m['agents'], m['all']; usd = t['usd'] or 1e-9
    return (f"US$ {t['usd']:.2f} list price (main {a['usd']:.2f}, agents {b['usd']:.2f}); {b['agents']} agents; calls {a['calls']}+{b['calls']}; "
            f"peak main {m['peak'] / 1e3:.0f}k, agent {m['agent_peak'] / 1e3:.0f}k; compactions {m['compact']}; " + ', '.join(f'{k} {v / usd:.0%}' for k, v in m['kinds'].most_common())
            + (f"; US$ INCOMPLETE, no price for {', '.join(sorted(t['unpriced']))}" if t['unpriced'] else ''))


def codex_index(warn):
    """Every Codex chat: id -> root chat, file, folder."""
    metas = {}
    for f in sorted([*CODEX.glob('sessions/**/rollout-*.jsonl'), *CODEX.glob('archived_sessions/rollout-*.jsonl')]):
        try:
            with open(f, encoding='utf-8', errors='replace') as o: p = json.loads(o.readline()).get('payload') or {}
            metas[p['id']] = (p.get('session_id') or p['id'], f, p.get('cwd') or '')
        except (OSError, ValueError, AttributeError, KeyError, TypeError): warn['Codex logs have no recognisable header, not counted'] += 1
    return metas


def codex_read(f, warn):
    """One Codex chat; its counter is cumulative."""
    out = figures(); best = {}; last = 0
    for j in rows(f, b'"token_count"', b'"turn_context"'):
        if j is None: warn['log lines are not JSON objects'] += 1; continue
        p = j.get('payload')
        if not isinstance(p, dict): continue
        if j.get('type') == 'turn_context': out['models'][str(p.get('model') or 'unnamed model')] += 1; continue
        if p.get('type') != 'token_count' or not p.get('info'): continue
        u = p['info'].get('total_token_usage') if isinstance(p['info'], dict) else None
        if not isinstance(u, dict) or not isinstance(u.get('total_tokens'), int): warn['Codex token counts are in an unknown format, not counted'] += 1; continue
        n = u['total_tokens']
        if n < last: warn['Codex counters went backwards: the largest value is used, the total may be low'] += 1
        last = n
        if n >= best.get('total_tokens', 0): best = u
    if not best: warn['Codex chats have no token count'] += 1
    g = lambda k: best.get(k) if isinstance(best.get(k), int) else 0
    hit, w = g('cached_input_tokens'), g('cache_write_input_tokens')
    out['tokens'].update(dict(zip(CLASSES, (max(g('input_tokens') - hit - w, 0), w, hit, g('output_tokens'))))); out['unpriced']['Codex'] = g('total_tokens')
    return out


def codex_chat(root, metas, warn):
    """(figures of the main chat, [(file, figures)] of its agents)"""
    main, subs = figures(), []
    for i, (r, f, _) in metas.items():
        if r != root: continue
        fig = codex_read(f, warn)
        if i == root: main = fig
        else: fig['agents'] = 1; subs.append((f, fig))
    return main, subs


def codex_line(main, subs):
    n = lambda f: f['unpriced']['Codex']; a = total(x for _, x in subs); t = total((main, a))['tokens']; inp = t['input'] + t['cache_write'] + t['cache_read']; hit = t['cache_read']
    return (f"{n(main) + n(a):,} tokens (main {n(main):,}, agents {n(a):,}); {len(subs)} agents; "
            f"input {inp:,} of which {hit:,} cached ({hit / (inp or 1):.0%}); output {t['output']:,}. Tokens only: no price is computed for Codex")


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
        return dict(agents=f['agents'], claude_calls=f['calls'], tokens=t, usd=round(f['usd'], 6) if f['calls'] else None, usd_complete=not f['unpriced'],
                    unpriced_tokens=dict(f['unpriced']), models=sorted(f['models']))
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
    return dict(format=FORMAT, scope=scope, prices_date=PRICED, total=dict(basis='measured', **public(total([coordinator, *(e['fig'] for e in agents)]))),
                coordinator=dict(basis='measured', **public(coordinator)), units=units, rework=group(again), unattributed=group(rest), warnings=warnings(warn))


def warnings(warn): return [f'{n} {k}' for k, n in sorted(warn.items())]


def short(n): return f'{n / 1e6:.1f}M' if n >= 999_500 else f'{n / 1e3:.0f}k' if n >= 1000 else str(n)


def spent(g):
    usd = '' if g['usd'] is None else f", US$ {g['usd']:.2f}" + ('' if g['usd_complete'] else '+')
    return f"{short(g['tokens']['total'])} tokens{usd}"


def details(d):
    """The lines after the summary; short, since an agent pays to read them."""
    us, many = d['units'], len({u['plan'] for u in d['units']}) > 1; out = []; groups = [d['coordinator'], d['unattributed'], *us]
    if us:
        out.append(f'unit | tries | agents | tokens | US$ (Claude list prices of {PRICED}) | models')
        for u in us:
            name = (f"{u['plan'] or '?'} " if many else '') + u['unit'] + ('~' if u['basis'] == 'estimated' else '')
            tries = '+'.join((str(t['attempt'] or '') + (' fix' if t['fix'] else '')).strip() for t in u['tries'])
            usd = '-' if u['usd'] is None else f"{u['usd']:.2f}" + ('' if u['usd_complete'] else '+')
            out.append(f"{name} | {tries} | {u['agents']} | {short(u['tokens']['total'])} | {usd} | {', '.join(m.replace('claude-', '') for m in u['models'])}")
        r = d['rework']; out.append('rework (after the first try): ' + (f"{r['agents']} agents, {spent(r)}" + (' (estimated)' if r['basis'] == 'estimated' else '') if r['agents'] else 'none recorded'))
    if d['unattributed']['agents']: out.append(f"unattributed: {d['unattributed']['agents']} agents, {spent(d['unattributed'])}")
    out.append(f"coordinator: {spent(d['coordinator'])} (measured, whole chat; not split per unit)")
    if any(u['basis'] == 'estimated' for u in us): out.append("~ estimated: the unit comes from the agent's description, not from a `coord:` line in its brief; the tokens are measured")
    if any(g['usd'] is not None and not g['usd_complete'] for g in groups): out.append('+ incomplete: some tokens have no price')
    return out


def show(d, first, a, detailed=True):
    if a.json: print(json.dumps(d, indent=1)); return
    print('\n'.join([first, *(details(d) if detailed else []), *(f'warning: {w}' for w in d['warnings'])]))


def one_codex(sid, a):
    warn = Count(); metas = codex_index(warn); root = next((r for i, (r, *_) in metas.items() if i.startswith(sid)), None)
    if not root: return False
    main, subs = codex_chat(root, metas, warn); es = entries('codex', root, subs, {f: codex_unit(f) for f, _ in subs})
    show(report(dict(source='codex', session=root), main, es, warn), codex_line(main, subs), a, any(e['unit'] for e in es)); return True


def one_claude(f, a):
    m = measure(f); es = entries('claude', f.stem, m['subs'], {x: claude_unit(x) for x, _ in m['subs']})
    show(report(dict(source='claude', session=f.stem), m['main'], es, m['warn']), line(m), a, m['coord'] or any(e['unit'] for e in es))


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
    want = a.plan.lower(); warn = Count(); claude, mains = {}, set()
    for d in LOGS.glob('*'):
        if not d.is_dir() or a.project.lower() not in d.name.lower(): continue
        mains |= {d / f'{s.parent.name}.jsonl' for s in d.glob('*/subagents')} | {d / f'{s}.jsonl' for s in flat(d)}
    for m in mains:
        if recent(m, a): claude[m] = {f: claude_unit(f) for f in agents_of(m)}
    metas = codex_index(warn); codex = collections.defaultdict(dict)
    for i, (r, f, cwd) in metas.items():
        if i != r and a.project.lower() in folder_name(cwd).lower() and recent(f, a): codex[r][f] = codex_unit(f)
    tags = lambda us: {u['plan'] for u in us.values() if u and u['plan']}
    names = {p for us in (*claude.values(), *codex.values()) for p in tags(us) if want in p.lower()}; exact = {p for p in names if p.lower() == want}; names = exact or names
    if len(names) > 1: raise SystemExit(f"several plans match: {', '.join(sorted(names))}")
    name = next(iter(names), a.plan); main, es, seen, chats, places = figures(), [], set(), Count(), set()
    def take(source, session, fig, subs, units, place):
        others = tags(units) - {name}; got = entries(source, session, subs, units); mine = [e for e in got if not e['unit'] or e['plan'] == name or not e['plan'] and not others]
        for e in mine: e['plan'] = name if e['unit'] else None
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
    d = report(dict(source='all', plan=name, chats=dict(chats)), main, es, warn)
    show(d, f"plan {name}: {spent(d['total'])}; chats: {', '.join(f'{n} {k}' for k, n in chats.items())}", a)


def compare(a):
    groups = {True: [], False: []}; warn = Count()
    for f in LOGS.glob('*/*.jsonl'):
        if f.name.startswith('agent-') or not recent(f, a) or a.project.lower() not in f.parent.name.lower(): continue
        m = measure(f); warn.update(m['warn'])
        if m['main']['calls'] > 5: groups[m['coord']].append((f, m))
    out = []
    for k, name in ((True, 'with /coord'), (False, 'without')):
        g = groups[k]; s = total(m['all'] for _, m in g); n, t = s['calls'], s['usd']; cuts = sum(m['compact'] for _, m in g)
        out.append(dict(coord=k, basis='measured', sessions=len(g), claude_calls=n, tokens={x: s['tokens'][x] for x in CLASSES}, usd=round(t, 6), usd_complete=not s['unpriced'], unpriced_tokens=dict(s['unpriced']), compactions=cuts))
        if not a.json: print(f'{name}: {len(g)} sessions, US$ {t:.2f}' + (' (INCOMPLETE)' if s['unpriced'] else '') + f', {n} calls' + (f', US$ {t / n:.4f} per call, US$ {t / len(g):.2f} per session, {cuts} compactions' if n else ''))
    if a.json: print(json.dumps(dict(format=FORMAT, scope=dict(source='claude', days=a.days), prices_date=PRICED, groups=out, warnings=warnings(warn)), indent=1)); return
    for f, m in sorted(groups[True], key=lambda x: -x[1]['all']['usd'])[:12]: print(f'  {f.parent.name[-28:]}/{f.stem[:8]}: {line(m)}')
    print('Compare cost per closed unit of similar work (plan log), not cost per call: cheaper calls can still mean more calls.')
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
