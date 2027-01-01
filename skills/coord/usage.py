"""What sessions cost: the price table, and the cost command for Claude Code and Codex logs."""
import collections, glob, json, os, pathlib, re, time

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


def commands(sub):
    c = sub.add_parser('cost'); c.add_argument('what', nargs='?'); c.add_argument('--days', type=float); c.add_argument('--project', default=''); c.set_defaults(go=cost)
