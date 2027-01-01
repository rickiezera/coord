"""cost: units, tries, rework and what the logs do not say, from synthetic Claude Code and Codex logs."""
import json, pathlib, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_coord import PLANS, Base

OPUS, SONNET = 'claude-opus-5-6', 'claude-sonnet-5-6'


def call(i, model=OPUS, inp=100_000, out=10_000, **more):
    return {'type': 'assistant', 'message': {'id': i, 'model': model, 'usage': {'input_tokens': inp, 'output_tokens': out, **more}}}


def user(text): return {'type': 'user', 'message': {'role': 'user', 'content': text}}


class Usage(Base):
    def setUp(self):
        super().setUp(); self.claude, self.codex = self.home / 'cc', self.home / 'cx'
        self.env.update(CLAUDE_CONFIG_DIR=str(self.claude), CODEX_HOME=str(self.codex))

    def write(self, f, rows):
        f.parent.mkdir(parents=True, exist_ok=True); f.write_text(''.join((r if isinstance(r, str) else json.dumps(r)) + '\n' for r in rows), encoding='utf-8')

    def session(self, sid, main, folder='proj', **agents):
        """agents: name=(first message, description or None, *rows)"""
        d = self.claude / 'projects' / folder; self.write(d / f'{sid}.jsonl', main)
        for n, (brief, desc, *rows) in agents.items():
            self.write(d / sid / 'subagents' / f'agent-{n}.jsonl', [{'type': 'attachment'}, user(brief), *rows])
            if desc: (d / sid / 'subagents' / f'agent-{n}.meta.json').write_text(json.dumps({'description': desc}))

    def rollout(self, i, root, total, *texts, cwd='/w/proj', late=(), **meta):
        msg = lambda role, t: {'type': 'response_item', 'payload': {'type': 'message', 'role': role, 'content': [{'type': 'input_text', 'text': t}]}}
        u = {'input_tokens': total, 'cached_input_tokens': total // 2, 'output_tokens': 10, 'total_tokens': total + 10}
        self.write(self.codex / 'sessions' / '2027' / f'rollout-{i}.jsonl', [
            {'type': 'session_meta', 'payload': {'id': i, 'session_id': root, 'cwd': cwd, **meta}}, {'type': 'turn_context', 'payload': {'model': 'gpt-x'}},
            msg('user', '# AGENTS.md instructions'), *(msg('user', t) for t in texts), msg('assistant', 'ok'), *(msg('user', t) for t in late),
            {'type': 'event_msg', 'payload': {'type': 'token_count', 'info': None}},
            {'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {'total_token_usage': u}}}])

    def cost(self, *a, **env): return self.py(PLANS, 'cost', *a, **env)

    def data(self, *a, **env): return json.loads(self.cost(*a, '--json', **env))

    def test_units_tries_and_rework(self):
        self.session('s1', [call('m')], a=('coord: shop U3\nDo it', None, call('a')), b=('coord: shop U3 try 2\nAgain', None, call('b', SONNET)),
                     c=('coord: shop U4 fix\nRepair', None, call('c')), d=('Look around', None, call('d')))
        o = self.cost('s1'); self.assertTrue(o.startswith('550,000 tokens (main 110,000, agents 440,000); 4 agents; new input 500k, cache write 0, cache read 0, output 50k; calls 1+4; peak context main 100k, agents 100k; compactions 0\n'), o)
        for s in ('U3 | 1+2 | 2 | 220k | 200k/0/0/20k | 100k | opus-5-6, sonnet-5-6', 'U4 | fix | 1 | 110k | 100k/0/0/10k', 'first try): 2 agents, 220k tokens (200k/0/0/20k)', 'unattributed: 1 agents', 'coordinator: 110k tokens (100k/0/0/10k) (measured'): self.assertIn(s, o)
        self.assertNotIn('estimated', o); self.assertNotIn('warning', o)
        d = self.data('s1'); self.assertEqual((d['format'], d['warnings']), (2, []))
        u = d['units'][0]; self.assertEqual((u['plan'], u['unit'], u['basis'], [t['attempt'] for t in u['tries']]), ('shop', 'U3', 'measured', [1, 2]))
        self.assertEqual(u['tries'][1]['executors'][0]['id'], 'agent-b'); self.assertEqual(d['rework']['agents'], 2)
        parts = [d['coordinator'], d['unattributed'], *d['units']]
        for k in d['total']['tokens']: self.assertEqual(d['total']['tokens'][k], sum(p['tokens'][k] for p in parts), k)
        self.assertEqual(d['total']['calls'], sum(p['calls'] for p in parts)); self.assertEqual(d['total']['peak_context'], max(p['peak_context'] for p in parts))

    def test_tag_counts_only_on_the_first_line_of_the_brief(self):
        for n, brief in enumerate(('Do it\ncoord: shop U3', ' coord: shop U3', '> coord: shop U3', 'coord: shop U3 and more', 'Coord: shop U3', 'coord: U3', 'coord: shop U3 try x')):
            self.session(f's{n}', [call('m')], a=(brief, None, call('a'), user('coord: shop U9')))
            self.assertEqual(self.data(f's{n}')['units'], [], brief)
        self.session('list', [call('m')], a=([{'type': 'text', 'text': '<system-reminder>x</system-reminder>'}, {'type': 'text', 'text': 'coord: my shop U3\r\nDo'}], None, call('a')))
        self.assertEqual(self.data('list')['units'][0]['plan'], 'my shop')

    def test_description_is_only_an_estimate(self):
        self.session('s1', [call('m')], a=('Do it', 'U2 plan parser', call('a')), b=('Do it', 'Check U2', call('b')), c=('coord: shop U5', 'U7 wrong', call('c')), d=('More', 'U2 parser', call('d')), e=('x', 'U6 x try 2', call('e')))
        o = self.cost('s1'); self.assertIn('U2~ | 1 | 2', o); self.assertIn('~ estimated', o); self.assertIn('110k tokens (100k/0/0/10k) (estimated)', o); self.assertIn('warning: 2 agents of U2 do not say which try', o)
        d = self.data('s1'); self.assertEqual([(u['unit'], u['basis'], u['plan']) for u in d['units']], [('U2', 'estimated', 'shop'), ('U5', 'measured', 'shop'), ('U6', 'estimated', 'shop')])
        self.assertEqual(d['unattributed']['agents'], 1); self.assertEqual(d['coordinator']['basis'], 'measured')

    def test_plain_session_stays_one_line(self):
        self.session('s1', [call('m')], a=('Do it', None, call('a'))); self.assertEqual(len(self.cost('s1').splitlines()), 1)

    def test_unknown_model(self):
        self.session('s1', [call('m'), call('n', 'zeta-9', 200_000), call('z', '<synthetic>', 0, 0)], a=('coord: shop U1', None, call('a', 'zeta-9')))
        o = self.cost('s1')
        for s in ('430,000 tokens', 'calls 2+1', 'peak context main 200k', 'U1 | 1 | 1 | 110k | 100k/0/0/10k | 100k | zeta-9'): self.assertIn(s, o)
        self.assertNotIn('synthetic', o); self.assertNotIn('warning', o)
        d = self.data('s1'); self.assertEqual(d['total']['models'], [OPUS, 'zeta-9']); self.assertEqual(d['total']['tokens']['total'], 430_000)

    def test_token_classes(self):
        self.session('s1', [call('m', inp=1, out=2, cache_creation_input_tokens=30, cache_read_input_tokens=400, cache_creation={'ephemeral_5m_input_tokens': 10})])
        self.assertIn('new input 1, cache write 30, cache read 400, output 2;', self.cost('s1'))
        self.assertEqual(self.data('s1')['total']['tokens'], dict(input=1, cache_write=30, cache_read=400, output=2, total=433))

    def test_peak_context_and_compactions(self):
        cut = {'type': 'system', 'subtype': 'compact_boundary', 'uuid': 'c'}
        self.session('s1', [call('m'), cut], a=('coord: shop U1', None, call('a', inp=160_000), cut | {'uuid': 'd'}), b=('coord: shop U2', None, call('b', inp=150_000)))
        o = self.cost('s1')
        for s in ('agents 160k (over 150k); compactions 2', '| 160k! |', '| 150k |', '! an agent went over the 150k'): self.assertIn(s, o)
        d = self.data('s1'); self.assertEqual((d['total']['peak_context'], d['total']['compactions'], d['coordinator']['peak_context']), (160_000, 2, 100_000))

    def test_strange_claude_lines_are_reported(self):
        odd = [call('m'), '{"usage" broken', '[1, "usage"]', {'type': 'assistant', 'message': {'id': 'q', 'model': OPUS, 'usage': {'tokens': 5}}}, {'type': 'assistant', 'message': {'id': 'r', 'usage': 7}},
               {'type': 'assistant', 'message': 'usage'}, {'type': 'assistant', 'uuid': 'k', 'message': {'model': OPUS, 'usage': {'input_tokens': 5, 'output_tokens': 'many'}}},
               call('v', video_tokens=9), {**call('w'), 'isSidechain': True}]
        self.session('s1', odd, a=('x', None)); self.write(self.claude / 'projects/proj/s1/subagents/workflows/w/journal.jsonl', [{'type': 'started'}])
        o = self.cost('s1'); self.assertIn('1 agents; new input', o); self.assertIn('calls 3+0', o)
        for s in ('2 log lines are not JSON objects', '3 assistant lines have no usage', '1 messages have no id', '1 usage entries have a value that is not a number', 'unknown field video_tokens', '1 agent lines inside a main log', '1 log files have no usage recognised'): self.assertIn(s, o)

    def test_unfinished_last_line_is_normal(self):
        self.session('s1', [call('m')]); f = self.claude / 'projects/proj/s1.jsonl'; f.write_text(f.read_text() + '{"usage": ')
        self.assertNotIn('warning', self.cost('s1'))

    def test_agents_logged_next_to_the_session(self):
        self.session('s1', [call('m')]); self.write(self.claude / 'projects/proj/agent-9.jsonl', [{**user('coord: shop U1'), 'sessionId': 's1'}, {**call('a'), 'sessionId': 's1', 'isSidechain': True}])
        self.assertIn('agents 110,000); 1 agents', self.cost('s1')); self.assertIn('coordinator: 110k tokens (100k/0/0/10k) (measured', self.cost('--plan', 'shop'))

    def test_plan_across_chats_and_tools(self):
        self.session('s1', [call('m1')], a=('coord: shop U1', None, call('a')), b=('hi', None, call('b')))
        self.session('s2', [call('m1'), call('m2')], folder='proj-wt', a=('coord: shop U1 try 2', None, call('c')))  # resumed: repeats m1
        self.session('s3', [call('m3')], a=('coord: other U1', None, call('d'))); self.session('s4', [call('m4')], a=('hi', 'U1 x', call('e')))
        self.rollout('r', 'r', 1000); self.rollout('k', 'r', 500, 'coord: shop U2\nGo', late=['coord: shop U8'])
        o = self.cost('--plan', 'SHO')
        for s in ('plan shop: 551,520 tokens (new input 501k, cache write 0, cache read 750, output 50k); chats: 2 claude, 1 codex', 'U1 | 1+2 | 2 | 220k | 200k/0/0/20k |', 'U2 | 1 | 1 | 510 | 250/0/250/10 | 0 | gpt-x', 'coordinator: 221k tokens', '3 project folders'): self.assertIn(s, o)
        d = self.data('--plan', 'shop'); self.assertEqual([u['unit'] for u in d['units']], ['U1', 'U2']); self.assertEqual(d['scope']['chats'], {'claude': 2, 'codex': 1})
        self.assertEqual(self.data('--plan', 'shop', '--project', 'proj-wt')['rework']['agents'], 1)
        self.py(PLANS, 'cost', '--plan', 'zzz', code=1); self.py(PLANS, 'cost', '--plan', 'o', code=1); self.py(PLANS, 'cost', 's1', '--plan', 'shop', code=1)

    def test_plan_named_only_in_the_command(self):
        ask = user('<command-name>/coord</command-name><command-args>run shop s2</command-args>')
        self.session('s1', [ask, call('m')], a=('Do it', 'U2 pay', call('a'))); self.session('s2', [call('n')], a=('Do it', 'U3 pay', call('b')))
        d = self.data('--plan', 'shop'); self.assertEqual([(u['plan'], u['unit'], u['basis']) for u in d['units']], [('shop', 'U2', 'estimated')])

    def test_two_plans_in_one_chat(self):
        self.session('s1', [call('m')], a=('coord: shop U1', None, call('a')), b=('coord: blog U1', None, call('b')))
        o = self.cost('s1'); self.assertIn('shop U1 |', o); self.assertIn('blog U1 |', o)
        o = self.cost('--plan', 'shop'); self.assertIn('also ran blog', o); self.assertIn('plan shop: 220,000 tokens', o)

    def test_codex_chat(self):
        self.rollout('r', 'r', 1000); self.rollout('k', 'r', 500, 'coord: shop U2 try 2\nGo'); self.rollout('j', 'r', 300, 'Look', late=['coord: shop U9'])
        o = self.cost(CODEX_THREAD_ID='r'); self.assertTrue(o.startswith('1,830 tokens (main 1,010, agents 820); 2 agents; new input 900, cache read 900, output 30; calls 1+2; peak context main 0, agents 0; compactions 0\n'), o)
        for s in ('U2 | 2 | 1 | 510 | 250/0/250/10 | 0 | gpt-x', 'unattributed: 1 agents, 310 tokens', 'first try): 1 agents, 510 tokens'): self.assertIn(s, o)
        d = self.data('r'); self.assertEqual(d['total']['tokens'], dict(input=900, cache_write=0, cache_read=900, output=30, total=1830))

    def named(self, i, name, total=100, *texts, root='x1', **meta):
        """A Codex agent as it is logged: a task name, and a brief that cannot be read."""
        self.rollout(i, root, total, *texts, agent_path=f'/root/{name}', thread_source='subagent', **meta)

    def test_codex_unit_from_the_task_name(self):
        self.rollout('x1', 'x1', 100)
        self.named('a', 'u1_shop_cart_v2', 100); self.named('b', 'u1_try2_shop_cart_v2', 200); self.named('c', 'u2_fix_shop_cart_v2', 300)
        d = self.data('x1'); self.assertEqual([(u['plan'], u['unit'], u['basis'], [(t['attempt'], t['fix']) for t in u['tries']]) for u in d['units']],
                                              [('shop_cart_v2', 'U1', 'measured', [(1, False), (2, False)]), ('shop_cart_v2', 'U2', 'measured', [(None, True)])])
        self.assertEqual((d['rework']['agents'], d['unattributed']['agents'], d['warnings']), (2, 0, []))
        for plan in ('shop-cart.v2', 'Shop_Cart_V2', 'cart'):
            d = self.data('--plan', plan); self.assertEqual([u['unit'] for u in d['units']], ['U1', 'U2'], plan)
        self.assertIn('plan shop-cart.v2: ', self.cost('--plan', 'shop-cart.v2'))

    def test_codex_plan_joins_task_names_and_readable_tags(self):
        self.session('s1', [call('m')], a=('coord: shop-cart.v2 U1', None, call('a')))
        self.rollout('x1', 'x1', 100); self.named('b', 'u2_shop_cart_v2')
        d = self.data('--plan', 'shop-cart.v2'); self.assertEqual([(u['plan'], u['unit']) for u in d['units']], [('shop-cart.v2', 'U1'), ('shop-cart.v2', 'U2')])
        self.assertEqual(d['scope']['chats'], {'claude': 1, 'codex': 1})

    def test_codex_other_task_names_stay_unattributed(self):
        self.rollout('x1', 'x1', 100)
        for n, name in enumerate(('stats', 'alpha_u1', 'u1', 'u1-shop', 'U1_Shop', 'unit1_shop')): self.named(f'a{n}', name)
        d = self.data('x1'); self.assertEqual((d['units'], d['unattributed']['agents']), ([], 6))

    def test_codex_automatic_reviews_are_not_agents(self):
        self.rollout('x1', 'x1', 100, thread_source='user'); self.named('a', 'u1_shop', 200)
        self.rollout('g1', 'x1', 300, thread_source='guardian_review', source={'subagent': {'other': 'guardian'}})
        self.rollout('g2', 'x1', 400, 'coord: other U9', thread_source='guardian_review')
        o = self.cost('x1'); self.assertTrue(o.startswith('1,040 tokens (main 830, agents 210); 1 agents;'), o)
        self.assertIn('warning: 2 Codex automatic approval reviews are not agents: their tokens are counted in main (coordinator)', o); self.assertNotIn('unattributed', o)
        for a in (('x1',), ('--plan', 'shop')):
            d = self.data(*a); self.assertEqual((d['total']['agents'], d['total']['tokens']['total'], d['coordinator']['tokens']['total']), (1, 1040, 830), a)
            self.assertEqual([u['unit'] for u in d['units']], ['U1'], a)

    def test_codex_calls_peak_and_compactions(self):
        count = lambda n, size: {'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {'total_token_usage': {'input_tokens': n, 'output_tokens': 0, 'total_tokens': n}, 'last_token_usage': {'input_tokens': size}}}}
        self.write(self.codex / 'sessions' / 'rollout-a.jsonl', [{'type': 'session_meta', 'payload': {'id': 'a'}}, count(100, 100), count(100, 100), {'type': 'compacted', 'payload': {}}, count(400, 300)])
        self.assertIn('calls 2+0; peak context main 300, agents 0; compactions 1', self.cost('a'))

    def test_strange_codex_logs_are_reported(self):
        d = self.codex / 'sessions'; count = lambda u: {'type': 'event_msg', 'payload': {'type': 'token_count', 'info': u}}
        self.write(d / 'rollout-a.jsonl', [{'type': 'session_meta', 'payload': {'id': 'a'}}, count({'total_token_usage': {'total_tokens': 50}}), count({'total_token_usage': {'total_tokens': 20}}), count({'sum': 1}), '{"token_count"'])
        self.write(d / 'rollout-b.jsonl', ['nope']); self.write(d / 'rollout-c.jsonl', [[1]]); self.write(d / 'rollout-d.jsonl', [{'type': 'session_meta', 'payload': {'id': 'd', 'session_id': 'a'}}])
        o = self.cost('a')
        for s in ('warning: 50 tokens differ between a Codex total', 'went backwards', '1 Codex token counts are in an unknown format', '2 Codex logs have no recognisable header', '1 Codex chats have no token count', '1 log lines are not JSON objects'): self.assertIn(s, o)

    def test_days(self):
        rows = [call(f'm{i}') for i in range(6)]; self.session('s1', rows); self.session('s2', [user('<command-name>/coord</command-name>'), *rows, call('x', 'zeta-9')])
        o = self.cost('--days', '1')
        self.assertIn('with /coord: 1 sessions, 7 calls, 770,000 tokens (new input 700k, cache write 0, cache read 0, output 70k), 110k per call, 770k per session, 0 compactions', o)
        self.assertIn('without: 1 sessions, 6 calls, 660,000 tokens', o); self.assertIn('does not compare equivalent work', o); self.assertNotIn('warning:', o)
        d = self.data('--days', '1'); self.assertEqual(d['format'], 2); self.assertEqual([(x['coord'], x['calls'], x['tokens']['input']) for x in d['groups']], [(True, 7, 700_000), (False, 6, 600_000)])


if __name__ == '__main__':
    unittest.main()
