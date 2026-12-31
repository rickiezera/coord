"""Support for /coord. Standard library only; writes nothing in the project.

  python plans.py help                    the commands of /coord
  python plans.py list                    plans with open work in the repo and its worktrees
  python plans.py list <plan>             that plan, item by item
  python plans.py run "command" [--tail 5]       full output goes to a temp file; prints exit code, grouped errors and the end
  python plans.py cost [session-id]       list-price cost of a session and its agents (default: this session; Codex: tokens)
  python plans.py cost --days 7 [--project text]   sessions that used /coord against those that did not (Claude Code only)
"""
import argparse, collections, glob, hashlib, json, os, pathlib, re, subprocess, sys, tempfile, time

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
    r = subprocess.run(['git', '-C', str(d), *a], capture_output=True, text=True, encoding='utf-8', errors='replace')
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


def scan(folder, everything=False):
    top = git(folder, 'rev-parse', '--show-toplevel').strip()
    trees = [l[9:] for l in git(folder, 'worktree', 'list', '--porcelain').splitlines() if l.startswith('worktree ')] if top else [folder]
    found = collections.defaultdict(dict)
    for t in trees:
        t = pathlib.Path(t)
        if not t.is_dir(): continue
        names = git(t, 'ls-files', '-co', '--exclude-standard', '*.md').splitlines() if top else [p.relative_to(t).as_posix() for p in t.rglob('*.md')]
        for n in set(names):
            if OLD.search(n) or not (HOME.search(n) or NAME.search(n.rsplit('/', 1)[-1])): continue
            try: s = (t / n).read_text(encoding='utf-8-sig', errors='replace')
            except OSError: continue
            b = [(m.lower(), (u.strip() + ' ' + x).strip()) for u, m, x in BOX.findall(s)]; c = collections.Counter(m for m, _ in b); nx = NEXT.search(s)
            if not everything and not (c[' '] + c['~'] + c['!']) and not (HOME.search(n) and nx): continue
            when = git(t, 'log', '-1', '--format=%ct', '--', n).strip(); dirty = git(t, 'status', '--porcelain', '--', n).strip()
            found[n].setdefault(hashlib.md5(s.encode()).hexdigest(), []).append((int((t / n).stat().st_mtime) if dirty or not when else int(when), t.as_posix(), c, b, nx))
    rows = []
    for n, versions in found.items():
        stem = n.rsplit('/', 1)[-1][:-3].lower().replace('_todo', '')
        # owner: the worktree named after the plan, then the newest text; equal copies fall to the first tree (main folder)
        best = max((v for vs in versions.values() for v in vs[:1] + [x for x in vs[1:] if x[1].rsplit('/', 1)[-1].lower() == stem]), key=lambda v: (v[1].rsplit('/', 1)[-1].lower() == stem, v[0])); rows.append((best, n, len(versions)))
    return sorted(rows, key=lambda r: -r[0][0])


def show(folder, want):
    key = lambda x: re.sub(r'[^a-z0-9]+', '_', x.lower().replace('\\', '/').removesuffix('.md')).strip('_'); q = key(want); rows = scan(folder, True)
    hit = [r for r in rows if key(r[1]) == q or key(pathlib.Path(r[1]).stem) == q] or [r for r in rows if q in key(pathlib.Path(r[1]).stem)]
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
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); p.add_argument('cmd', choices=['help', 'list', 'run', 'cost']); p.add_argument('what', nargs='?'); p.add_argument('--days', type=float); p.add_argument('--project', default=''); p.add_argument('--tail', type=int, default=5)
    a = p.parse_args()
    if a.cmd == 'run': sys.exit(run(a.what or '', a.tail))
    print(HELP) if a.cmd == 'help' else cost(a) if a.cmd == 'cost' else show('.', a.what) if a.what else pending('.')
