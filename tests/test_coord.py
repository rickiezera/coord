"""python -m unittest discover tests"""
import json, os, pathlib, subprocess, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PLANS = ROOT / 'skills' / 'coord' / 'plans.py'
sys.path.insert(0, str(PLANS.parent)); sys.dont_write_bytecode = True
import plans

PLAN = '''# checkout
## S1: Payment
- [x] U1 Create the order table | files: db/ | after: none | check: pytest
- [~] U2 Charge the card | files: pay/ | after: U1 | check: pytest
**Stop: try a purchase**
## S2: Email
- [ ] U3 Send the receipt | files: mail/ | after: U2 | check: pytest
- [!] U4 Blocked thing
'''


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.home = pathlib.Path(t.name).resolve() / 'home dir'; self.home.mkdir()
        drop = ('CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'CODEX_THREAD_ID', 'CLAUDE_CODE_SESSION_ID')
        self.env = {k: v for k, v in os.environ.items() if k not in drop}
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home), PYTHONDONTWRITEBYTECODE='1')

    def py(self, *a, code=0, **env):
        r = subprocess.run([sys.executable, *map(str, a)], capture_output=True, text=True, encoding='utf-8', cwd=self.home, env={**self.env, **env})
        self.assertEqual(r.returncode, code, r.stdout + r.stderr); return r.stdout


class Plans(Base):
    def setUp(self):
        super().setUp(); (self.home / 'plans').mkdir(); (self.home / 'plans' / 'checkout.md').write_text(PLAN, encoding='utf-8')

    def test_list(self):
        o = self.py(PLANS, 'list'); self.assertIn('open 1, interrupted 1, blocked 1, done 1', o); self.assertIn('next: U3 Send the receipt', o)

    def test_list_in_git(self):
        subprocess.run(['git', 'init', '-q'], cwd=self.home, check=True, env=self.env)
        self.assertIn('plans/checkout.md', self.py(PLANS, 'list'))

    def test_list_one(self):
        o = self.py(PLANS, 'list', 'check'); self.assertIn('[x] U1 Create the order table', o); self.assertIn('-- Stop: try a purchase', o)
        self.assertIn('no plans match', self.py(PLANS, 'list', 'zzz'))

    def test_run_condenses_and_keeps_exit_code(self):
        (self.home / 'noisy.py').write_text("for i in range(200): print('ok', i)\nprint('ERROR: boom 7')\nfor i in range(50): print('ok', i)\nraise SystemExit(3)")
        o = self.py(PLANS, 'run', f'"{pathlib.Path(sys.executable).as_posix()}" noisy.py', code=3)
        self.assertIn('exit 3', o); self.assertIn('line 201: ERROR: boom 7', o); self.assertLess(len(o.splitlines()), 12)


class Clash(Base):
    def setUp(self):
        super().setUp(); (self.home / 'plans').mkdir(); self.git('init', '-q')

    def git(self, *a):
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *a], cwd=self.home, check=True, env=self.env, capture_output=True)

    def plan(self, name, *units, folder=None):
        d = (folder or self.home) / 'plans'; d.mkdir(exist_ok=True); (d / f'{name}.md').write_text(f'# {name}\n' + ''.join(f'- {u}\n' for u in units), encoding='utf-8')

    def clash(self, *a, code=0): return self.py(PLANS, 'clash', *a, code=code)

    def test_same_file_and_order(self):
        self.plan('a', '[~] U1 (base x, 2026-01-01 10:00:00) One | files: src/pay/ | after: none')
        self.plan('b', '[~] U1 (base x, 2026-01-01 10:00:05) Two | files: docs/x.md, `SRC\\Pay\\card.py` (new) | after: none', '[~] U2 (base x, 2026-01-01 10:00:05) Three | files: src/payments/ | after: none')
        o = self.clash('b', 'u1', 'u2'); self.assertIn('BUSY files src/pay: plans/a.md U1', o); self.assertIn('their mark is first', o); self.assertIn('U2: clear', o)
        self.assertIn('your mark is first', self.clash('a', 'u1'))

    def test_same_second_has_one_winner(self):
        for n in 'ab': self.plan(n, '[~] U1 (base x, 2026-01-01 10:00) One | files: x.py')
        self.assertEqual(sorted('your mark is first' in self.clash(n, 'u1') for n in 'ab'), [False, True])

    def test_finished_or_open_units_do_not_count(self):
        self.plan('a', '[x] U1 One | files: x.py', '[ ] U2 Two | files: x.py'); self.plan('b', '[~] U1 (base x, 2026-01-01 10:00) One | files: x.py')
        self.assertEqual(self.clash('b', 'u1').strip(), 'U1: clear')

    def test_uses_unknown_and_unmarked(self):
        self.plan('a', '[~] U1 One | files: a.py | uses: Port 3000', '[~] U2 Loose'); self.plan('b', '[ ] U1 Two | files: b.py | uses: build, port-3000')
        o = self.clash('b', 'u1')
        for x in ('BUSY uses port-3000', 'UNKNOWN', 'not marked [~] yet'): self.assertIn(x, o)

    def test_uncommitted(self):
        self.plan('b', '[~] U1 One | files: src/'); (self.home / 'src').mkdir(); (self.home / 'src' / 'olá mundo.py').write_text('1'); (self.home / 'other.py').write_text('1')
        o = self.clash('b', 'u1'); self.assertIn('CHANGED not committed: src/olá mundo.py', o); self.assertNotIn('other.py', o)

    def test_worktree(self):
        (self.home / 'x.py').write_text('1'); self.git('add', 'x.py'); self.git('commit', '-qm', 'x')
        tree = self.home.parent / 'tree'; self.git('worktree', 'add', '-q', str(tree))
        self.plan('a', '[~] U1 One | files: x.py', folder=tree); self.plan('b', '[~] U1 Two | files: x.py')
        o = self.clash('b', 'u1'); self.assertIn('MERGE files x.py: plans/a.md', o); self.assertNotIn('BUSY', o)

    def test_wrong_names(self):
        self.plan('b', '[ ] U1 One | files: x'); self.clash('zzz', 'u1', code=1); self.clash('b', 'u9', code=1); self.clash('b', code=2)

    def test_overlap(self):
        for a, b, hit in (('a', 'a', 1), ('a', 'ab', 0), ('a/b', 'a', 1), ('.', 'x', 1), ('src/*.py', 'src/a.py', 1), ('src/*.py', 'src/a.ts', 0), ('src/*.py', 'src', 1), ('**/x.py', 'x.py', 1),
                          ('src/{a,b}.ts', 'src/b.ts', 1), ('src/{a,b}.ts', 'src/c.ts', 0), ('app/[id]/p.tsx', 'app/i/p.tsx', 0), ('app/[id]/p.tsx', 'app/[id]', 1), ('a/*', 'b/*', 0), ('a/*', 'a/b/*', 1)):
            self.assertEqual(plans.overlap(a, b), bool(hit), (a, b)); self.assertEqual(plans.overlap(b, a), bool(hit), (b, a))


class Cost(Base):
    def test_claude(self):
        d = self.home / '.claude' / 'projects' / 'p'; (d / 'abc' / 'subagents').mkdir(parents=True)
        row = lambda i, model: json.dumps({'type': 'assistant', 'message': {'id': i, 'model': model, 'usage': {'input_tokens': 100_000, 'output_tokens': 10_000}}}) + '\n'
        (d / 'abc.jsonl').write_text(row('1', 'claude-opus-5-6') * 2); (d / 'abc' / 'subagents' / 'x.jsonl').write_text(row('2', 'claude-sonnet-5-6'))
        self.assertIn('US$ 0.90 list price (main 0.60, agents 0.30); 1 agents', self.py(PLANS, 'cost', CLAUDE_CODE_SESSION_ID='abc'))

    def test_codex(self):
        d = self.home / '.codex' / 'sessions' / '2026'; d.mkdir(parents=True)
        def chat(i, root, *totals):
            rows = [{'type': 'session_meta', 'payload': {'id': i, 'session_id': root}}] + [{'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {'total_token_usage': {'input_tokens': t, 'cached_input_tokens': t // 2, 'output_tokens': 10, 'total_tokens': t + 10}}}} for t in totals]
            (d / f'rollout-{i}.jsonl').write_text('\n'.join(map(json.dumps, rows)))
        chat('root', 'root', 100, 1000, 1000); chat('kid', 'root', 500); chat('other', 'other', 9999)
        for env in ({'CODEX_THREAD_ID': 'root'}, {'CODEX_THREAD_ID': 'kid'}):
            self.assertIn('1,520 tokens (main 1,010, agents 510); 1 agents', self.py(PLANS, 'cost', **env))
        self.assertIn('1,520 tokens', self.py(PLANS, 'cost', 'root'))
        self.py(PLANS, 'cost', code=1)

    def test_prices(self):
        for model, size, inp in (('claude-opus-5-6', 1, 4), ('claude-opus-5', 1, 5), ('claude-opus-5-20260101', 1, 5), ('claude-opus-4-8', 1, 5), ('claude-fable-5', 1, 10),
                                 ('claude-fable-5-1', 1, 10), ('claude-fable-5-2', 1, 8), ('claude-haiku-5-5', 100_000, .1), ('claude-haiku-5-5', 100_001, .5), ('claude-haiku-4-5-20251001', 200_000, 1)):
            self.assertAlmostEqual(plans.price(model, size)[0], inp, msg=model)
        self.assertIsNone(plans.price('other', 1))


class Install(Base):
    def test_cycle(self):
        c, x = (self.home / d / 'skills' / 'coord' for d in ('.claude', '.agents')); go = lambda *a: self.py(ROOT / 'install.py', *a)
        go('codex'); self.assertTrue((x / 'agents' / 'openai.yaml').exists()); self.assertFalse(c.exists())
        go(); self.assertTrue((c / 'plans.py').exists()); self.assertIn('up to date', go())
        (c / 'SKILL.md').write_text('mine'); self.assertIn('previous copy moved', go('claude'))
        self.assertEqual(next((self.home / '.claude' / 'skill-backups').glob('*/SKILL.md')).read_text(), 'mine')
        self.assertIn('/coord plan <request>', self.py(c / 'plans.py', 'help'))
        go('--uninstall'); self.assertFalse(c.exists() or x.exists()); self.assertIn('not installed', go('--uninstall'))


if __name__ == '__main__':
    unittest.main()
