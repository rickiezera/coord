"""ready and doctor, and the commands that read units no longer taking those in code blocks."""
import datetime, hashlib, json, os, pathlib, shutil, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_concurrency import Base as Trees, T
from test_parse import OLD
import doctor, parse, plans

GROUPS = ('executable', 'waiting_dependencies', 'waiting_approval', 'blocked')


def unit(i, after='none', files=None, state=' ', extra=''): return f'- [{state}] {i} Goal | files: {files or i.lower() + ".py"} | after: {after} | check: true{extra}\n'
def ago(**k): return (datetime.datetime.now() - datetime.timedelta(**k)).strftime('%Y-%m-%d %H:%M:%S')


class Base(Trees):
    def write(self, name, text, at=None):
        f = (at or self.home) / 'plans' / f'{name}.md'; f.parent.mkdir(exist_ok=True); f.write_bytes(text.encode()); return f

    def one(self, *units, name='a', at=None): return self.write(name, '## S1: a\n' + ''.join(units) + '**Stop: see**\n', at)

    def js(self, *a, at=None, code=0):
        p = self.start(*a, '--json', at=at); out, err = p.communicate(timeout=60); self.assertEqual((p.returncode, err), (code, ''), out); return json.loads(out)

    def ready(self, *a, **k):
        d = self.js('ready', *a, **k); rows = [r['id'] for g in GROUPS for r in d[g]]; self.assertEqual(len(rows), len(set(rows)))
        return d, {g: [r['id'] for r in d[g]] for g in GROUPS}

    def found(self, *a, code=0, **k): return {f['code']: f for f in reversed(self.js('doctor', *a, code=code, **k)['findings'])}

    def row(self, d, i): return next(r for g in GROUPS for r in d[g] if r['id'] == i)


class Ready(Base):
    def test_groups_and_chains(self):
        self.one(unit('U1', state='x'), unit('U2', 'U1'), unit('U3', 'U2'), unit('U4', 'U3, U1'), unit('U5', state='~').replace('U5 ', f'U5 (base x, {T}0) '), unit('U6', 'U5'))
        d, g = self.ready(); self.assertEqual(g, dict(executable=['U2'], waiting_dependencies=['U3', 'U4', 'U6'], waiting_approval=[], blocked=[]))
        self.assertEqual([(u['id'], u['since']) for u in d['in_progress']], [('U5', f'{T}0')]); self.assertEqual(self.row(d, 'U4')['waits_for'], [dict(id='U3', state=' ', done_in=[])])
        o = self.py('ready', 'a'); self.assertIn('U6 waits for U5 [~]', o); self.assertIn('can start now:\n  U2 Goal', o)

    def test_blocked_spreads(self):
        self.one(unit('U1', state='!'), unit('U2', 'U1'), unit('U3', 'U2'), unit('U4', 'U3', state='x'), unit('U5', 'U4'), unit('U6'))
        d, g = self.ready(); self.assertEqual((g['blocked'], g['executable']), (['U1', 'U2', 'U3'], ['U5', 'U6'])); self.assertEqual(self.row(d, 'U3')['reasons'][0]['unit'], 'U1')
        self.assertIn('U3 depends on U1: marked [!]', self.py('ready'))

    def test_faults(self):
        self.one(unit('U1', 'U2'), unit('U2', 'U1'), unit('U3', 'U2'), unit('U4', 'U99'), unit('U5', 'the API'), unit('U6'), unit('U6'), unit('U7', state='?'), unit('U8', 'U8'), '- [ ] U9 no fields\n', unit('U10'))
        d = self.js('ready'); kinds = {r['id']: r['reasons'][0]['kind'] for r in d['blocked']}; self.assertEqual([r['id'] for r in d['executable']], ['U10'])
        self.assertEqual(kinds, dict(U1='structure', U2='structure', U3='depends', U4='structure', U5='after', U6='structure', U7='structure', U8='structure', U9='no_files')); self.assertTrue(d['errors'])

    def test_approval(self):
        def text(one='x', stop='', two=' ', after='none'): return '## S1\n' + unit('U1', state=one) + f'**Stop: try a "purchase"{stop}**\n## S2\n' + unit('U2', after, state=two) + unit('U3') + '**Stop: two**\n## S3\n' + unit('U4')
        self.write('a', text()); d, g = self.ready(); self.assertEqual(g['waiting_approval'], ['U2', 'U3', 'U4'])
        self.assertEqual(self.row(d, 'U2')['stops'], [dict(session=1, line=3, text='try a "purchase"', closed=True)]); self.assertEqual([s['session'] for s in self.row(d, 'U4')['stops']], [1, 2])
        self.assertIn('Stop of session 1, line 3, all done, only the approval is missing: try a "purchase"', self.py('ready'))
        self.write('a', text(stop=' (approved 2026-01-31)')); self.assertEqual(self.ready()[1]['executable'], ['U2', 'U3'])
        for two in 'x~': self.write('a', text(two=two)); self.assertEqual((self.ready()[1]['executable'], self.ready()[1]['waiting_approval']), (['U3'], ['U4']))  # S2 began: S1 was approved
        self.write('a', text(one=' ', after='U1')); d, g = self.ready(); self.assertEqual((g['executable'], g['waiting_dependencies'], g['waiting_approval']), (['U1'], ['U2'], ['U3', 'U4']))
        self.assertFalse(self.row(d, 'U3')['stops'][0]['closed']); self.write('a', text(stop=' (approved yesterday)')); self.assertEqual(self.ready()[1]['executable'], [])

    def test_conflict_with_another_plan(self):
        self.one(unit('U1', files='x.py', state='~').replace('U1 ', f'U1 (base x, {T}0) '), name='b'); self.one(unit('U1', files='x.py'), unit('U2'), unit('U3', 'U2', files='x.py'))
        d, g = self.ready('a'); self.assertEqual((g['blocked'], g['executable'], g['waiting_dependencies']), (['U1'], ['U2'], ['U3'])); r = self.row(d, 'U1')['reasons'][0]
        self.assertEqual((r['kind'], r['plan'], r['unit'], r['since'], r['share']), ('busy', 'plans/b.md', 'U1', f'{T}0', ['x.py']))
        o = self.py('ready', 'a'); self.assertIn('plans/b.md U1', o); self.assertIn(f'{T}0', o); self.assertIn('BUSY', self.claim('a', 'u1', code=1))

    def test_conflict_with_another_tree(self):
        t = self.tree('t'); mark = lambda *a, **k: unit(*a, state='~', **k).replace(' Goal', f' (base x, {T}0) Goal')
        self.one(mark('U1', files='x.py'), mark('U2', files='y.py', extra=' | uses: port 3000'), name='b', at=t); self.one(unit('U1', files='x.py'), unit('U2', extra=' | uses: Port-3000'), unit('U3')); self.one(unit('U1', files='x.py'), unit('U2'), mark('U3'), at=t)
        d, g = self.ready('a'); self.assertEqual((g['executable'], g['blocked']), (['U1'], ['U2', 'U3'])); self.assertEqual(self.row(d, 'U1')['notes'][0]['kind'], 'merge')
        self.assertEqual(self.row(d, 'U2')['reasons'][0]['tree'], t.as_posix()); self.assertIn('BUSY same unit', self.row(d, 'U3')['reasons'][0]['text']); self.assertEqual(d['other_copies'], [dict(tree=t.as_posix(), units=['U3'])])

    def test_together(self):
        self.one(unit('U1', files='src/'), unit('U2', files='src/a.py'), unit('U3', extra=' | uses: port 1'), unit('U4', extra=' | uses: port-1'), unit('U5'))
        d = self.js('ready'); self.assertEqual(d['batches'], [['U1', 'U3', 'U5'], ['U2', 'U4']]); self.assertEqual([(p['a'], p['b'], p['share']) for p in d['pairs']], [('U1', 'U2', ['src/a.py']), ('U3', 'U4', ['uses port 1'])])
        o = self.py('ready'); self.assertIn('can run together: U1, U3, U5', o); self.assertIn('not together: U1, U2 (share src/a.py)', o)

    def test_which_plan(self):
        self.assertEqual(self.js('ready', code=2)['plans'], []); self.one(unit('U1')); self.one(unit('U1'), name='b'); self.one(unit('U1', state='x'), name='c')
        self.assertEqual(self.js('ready', code=2)['plans'], ['plans/a.md', 'plans/b.md']); self.assertIn('plans/a.md, plans/b.md', self.py('ready', code=2)); self.py('ready', 'zzz', code=2)
        self.assertIn('no open unit', self.py('ready', 'c')); self.assertEqual(self.ready('plans/b.md')[0]['plan'], 'plans/b.md'); self.py('ready', 'a', 'b', code=2)
        t = self.tree('t'); self.one(unit('U1'), name='only', at=t); self.assertEqual(self.ready('only')[0]['tree'], t.as_posix())

    def test_long_lists_are_cut(self):
        self.one(*[unit(f'U{i}') for i in range(1, 41)]); o = self.py('ready'); self.assertIn('28 more: U13', o); self.assertLess(len(o), 1500); self.assertEqual(len(self.js('ready')['executable']), 40)


class Doctor(Base):
    def test_healthy(self):
        self.assertEqual(self.py('doctor'), 'healthy: no plan with open work\n'); self.one(unit('U1'), unit('U2', 'U1')); self.assertEqual(self.py('doctor'), 'healthy: 1 plan, 2 units\n')
        self.assertEqual(self.js('doctor')['counts'], dict(error=0, warning=0, info=0)); self.assertEqual(self.js('doctor', 'zzz', code=2)['command'], 'doctor')

    def test_errors(self):
        self.one(unit('U1', 'U7')); f = self.found(code=1)['structure']; self.assertEqual((f['severity'], f['plan'], f['line']), ('error', 'plans/a.md', 2)); self.assertIn('error plans/a.md:2 U1 depends on U7', self.py('doctor', code=1))
        self.one('- [ ] U1 a\n', '- [x] U2 b | files: none | after: U1 | check: x\n'); f = self.found()['format']; self.assertEqual((f['severity'], len(f['details'])), ('warning', 2)); self.assertEqual(f['next'], 'check plans/a.md')

    def test_copies_that_differ(self):
        self.one(unit('U1'), unit('U2'), unit('U3')); self.commit(); t = self.tree('t'); self.assertNotIn('copies_differ', self.found())
        self.one(unit('U1', state='x'), unit('U2', files='z.py'), unit('U3'), unit('U4'), at=t); f = self.found()['copies_differ']; h, o = self.home.as_posix(), t.as_posix()
        self.assertEqual([x['unit'] for x in f['details']], ['U1', 'U2', 'U4']); self.assertEqual(f['details'][0]['states'], {h: ' ', o: 'x'}); self.assertEqual(f['details'][1]['files'], {h: ['u2.py'], o: ['z.py']})
        self.assertIn(f'U1: [ ] in {h}; [x] in {o}', f['message']); self.assertIsNone(f['details'][2]['states'][h])
        self.one(unit('U1'), unit('U2'), unit('U3'), '\nlog\n', at=t); self.assertEqual(self.found()['copies_differ']['severity'], 'info')

    def test_started(self):
        mark = lambda when, i='U1', f='x.py': unit(i, state='~', files=f).replace(' Goal', f' (base none, {when}) Goal')
        self.one(mark(ago(hours=2))); f = self.found()['started']; self.assertEqual((f['severity'], f['details']['tree_exists'], f['details']['changed_files']), ('info', True, [])); self.assertIn('started 2 h ago', f['message']); self.assertIn('healthy', self.py('doctor'))
        (self.home / 'x.py').write_text('1'); self.one(mark(ago(days=5))); f = self.found()['started']; self.assertEqual((f['severity'], f['details']['changed_files']), ('warning', ['x.py'])); self.assertIn('5 days', f['message'])
        self.one(mark('2026-99-99 10:00')); self.assertIn('unknown time', self.found()['started']['message'])

    def test_started_in_conflict(self):
        mark = lambda when, f: unit('U1', state='~', files=f).replace(' Goal', f' (base none, {when}) Goal')
        self.one(mark(ago(hours=1), 'x.py')); self.one(mark(ago(hours=2), 'X.py'), name='b'); f = self.found()['in_conflict']; self.assertEqual((f['severity'], f['details']['plan'], f['details']['share']), ('warning', 'plans/b.md', ['x.py']))
        f = self.found('b')['in_conflict']; self.assertEqual((f['plan'], f['details']['plan']), ('plans/b.md', 'plans/a.md'))
        t = self.tree('t'); self.one(mark(ago(hours=3), 'x.py'), at=t); self.assertIn('started_twice', self.found())

    def test_missing_tree(self):
        self.one(unit('U1')); t = self.tree('t'); shutil.rmtree(t); self.assertIn(t.as_posix(), self.found()['missing_tree']['message'])

    def test_stale(self):
        f = self.one(unit('U1', files='gone.py'), unit('U2', files='new.py'), unit('U3', state='x', files='was/never.py'), unit('U4', state='!').replace(' Goal', f' (base deadbeef, {T}0) Goal'))
        (self.home / 'gone.py').write_text('1'); old = '2026-01-01T10:00:00'; self.env.update(GIT_COMMITTER_DATE=old, GIT_AUTHOR_DATE=old); self.commit()
        for k in ('GIT_COMMITTER_DATE', 'GIT_AUTHOR_DATE'): del self.env[k]
        self.assertNotIn('unchanged', self.found()); (self.home / 'gone.py').unlink(); self.commit(); d = self.found()  # until the repository moves on
        self.assertIn('with 1 commits', d['unchanged']['message']); self.assertEqual(d['unknown_base']['unit'], 'U4')
        every = [x for x in self.js('doctor')['findings'] if x['code'] == 'missing_files']; self.assertEqual([(x['severity'], x['details']) for x in every], [('warning', [dict(unit='U1', file='gone.py')]), ('info', [dict(unit='U3', file='was/never.py')])])
        f.write_bytes(f.read_bytes() + b'\nnews\n'); self.assertNotIn('unchanged', self.found())

    def test_only_loose_items(self):
        self.one(unit('U1', state='x', files='none'), '- [ ] tell Ana\n'); f = self.found()['only_loose_items']; self.assertEqual((f['severity'], f['line']), ('warning', 3))

    def test_old_plans(self):
        for n, s in OLD.items(): self.write(n, s)
        d = self.js('doctor'); self.assertEqual((d['counts']['error'], d['counts']['warning'], len(d['plans'])), (0, 0, 3)); self.assertTrue(all(p['old_format'] for p in d['plans']))
        for n in OLD: d, g = self.ready(n); self.assertTrue(d['old_format']); self.assertFalse(any(g.values())); self.assertIn('older format', self.py('ready', n))


class Fences(Base):
    EXAMPLE = '# a\n```md\n- [ ] U1 Example | files: e.py\n- [~] U8 Example | files: x.py\n**Stop: example**\n```\n'

    def test_commands_skip_code_blocks(self):
        for end in ('\n', '\r\n'):
            f = self.write('a', '\ufeff' + (self.EXAMPLE + unit('U1', files='x.py') + '~~~\n- [ ] loose\n~~~\n').replace('\n', end)); old = f.read_bytes()
            o = self.py('list', 'a'); self.assertIn('0 done, 0 started, 0 blocked, 1 open', o); self.assertNotIn('xample', o); self.assertNotIn('loose', o); self.assertEqual(self.ready()[1]['executable'], ['U1'])
            self.assertNotIn('BUSY', self.clash('a', 'u1')); self.assertIn('marked [~]', self.claim('a', 'u1')); new = f.read_bytes(); self.assertIn(b'- [ ] U1 Example', new); self.assertRegex(new, rb'- \[~\] U1 \(base [^)]*\) Goal'); self.assertIntact(f, old)
            self.assertIn('U8 is not in', self.claim('a', 'u8', code=1))

    def assertIntact(self, f, before):
        import re; self.assertEqual(re.sub(rb'\[~\] U1 \(base [^)]*\)', b'[ ] U1', f.read_bytes()), before)

    def test_open_block_hides_nothing(self):
        self.write('a', '```\n' + unit('U1') + unit('U2')); self.assertIn('2 open', self.py('list', 'a')); self.assertEqual(self.ready()[1]['executable'], ['U1', 'U2']); self.claim('a', 'u2'); self.assertIn('never closes', self.found()['format']['message'])

    def test_units_swallowed_by_a_later_block_are_reported(self):
        self.write('a', unit('U1') + '```\nexample\n' + unit('U2') + '```py\ncode\n```\n'); self.assertIn('U2 is only inside a code block', self.found()['format']['message'])

    def test_older_format_keeps_its_boxes(self):
        s = '- [ ] one\n```\n- [ ] two\n- [ ] U1 example\n```\n'; self.assertEqual(parse.boxes(s), [(' ', 'one'), (' ', 'two')]); self.assertEqual(parse.marks(s)[1][0], 3); self.assertEqual(parse.boxes(s + '- [ ] U1 x'), [(' ', 'one'), (' ', 'U1 x')])


class ReadOnly(Base):
    def test_nothing_is_written(self):
        t = self.tree('t'); self.one(unit('U1'), unit('U2', state='~')); self.one(unit('U1', state='x'), at=t); (self.home / 'u1.py').write_text('1'); self.commit(); os.utime(self.home / 'u1.py', (1, 1))  # git status would refresh the index
        def state(): return {p.relative_to(self.root).as_posix(): p.is_file() and (hashlib.md5(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for p in sorted(self.root.rglob('*'))}
        old = state()
        for c in ('ready', 'doctor'):
            for a in ((), ('a',), ('a', '--json'), ('none', '--json')): self.py(c, *a, code=2 if 'none' in a else 0)
        self.assertEqual(state(), old); self.assertFalse(list(pathlib.Path(doctor.__file__).parent.glob('__pycache__/doctor*')))


class NoGit(Base):
    repo = False

    def test_both(self):
        self.env['GIT_CEILING_DIRECTORIES'] = str(self.root); self.one(unit('U1')); self.assertEqual(self.ready()[1]['executable'], ['U1']); self.assertIn('healthy', self.py('doctor'))


del Trees

if __name__ == '__main__':
    unittest.main()
