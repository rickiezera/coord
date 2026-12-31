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
