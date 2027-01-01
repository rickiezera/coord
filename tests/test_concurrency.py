"""Plans in several worktrees and several processes at once. python -m unittest discover tests"""
import os, pathlib, re, subprocess, sys, tempfile, time, unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
PLANS = ROOT / 'skills' / 'coord' / 'plans.py'
sys.path.insert(0, str(PLANS.parent)); sys.dont_write_bytecode = True
import plans

T = '2026-01-01 10:00:0'
MARK = r'\(base [0-9a-z]+, \d{4}-\d\d-\d\d \d\d:\d\d:\d\d\)'


class Base(unittest.TestCase):
    repo = True

    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.root = pathlib.Path(t.name).resolve(); self.home = self.root / 'main dir'; self.home.mkdir()
        self.temp = self.root / 'temp'; self.temp.mkdir()
        self.env = {**os.environ, 'HOME': str(self.home), 'USERPROFILE': str(self.home), 'PYTHONDONTWRITEBYTECODE': '1', **dict.fromkeys(('TMPDIR', 'TEMP', 'TMP'), str(self.temp))}
        if self.repo: self.git('init', '-q'); self.git('config', 'core.autocrlf', 'false'); self.git('commit', '-q', '--allow-empty', '-m', 'start')

    def git(self, *a, at=None):
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *a], cwd=at or self.home, check=True, env=self.env, capture_output=True)

    def commit(self, at=None): self.git('add', '-A', at=at); self.git('commit', '-qm', 'x', at=at)

    def tree(self, name):
        t = self.root / name; self.git('worktree', 'add', '-q', str(t)); return t

    def plan(self, name, *units, at=None):
        f = (at or self.home) / 'plans' / f'{name}.md'; f.parent.mkdir(exist_ok=True); f.write_bytes((f'# {name}\n' + ''.join(f'- {u}\n' for u in units)).encode()); return f

    def start(self, *a, at=None):
        return subprocess.Popen([sys.executable, str(PLANS), *a], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', cwd=at or self.home, env=self.env)

    def py(self, *a, at=None, code=0):
        p = self.start(*a, at=at); out, err = p.communicate(timeout=60); self.assertEqual(p.returncode, code, out + err); return out + err

    def clash(self, *a, **k): return self.py('clash', *a, **k)

    def claim(self, *a, **k): return self.py('claim', *a, **k)

    def assertIntact(self, f, before):
        """Only marks changed, and nothing was left next to the plan."""
        self.assertEqual(re.sub(rb'\[~\] (U\d+) ' + MARK.encode(), rb'[ ] \1', f.read_bytes()), before); self.assertEqual([p.name for p in f.parent.iterdir() if p.suffix != '.md'], [])


class Copies(Base):
    """What clash sees when the copies of a plan differ."""
    def test_a_mark_hidden_by_the_owner_copy(self):
        t = self.tree('a'); self.plan('a', f'[~] U1 (base x, {T}0) One | files: x.py', '[ ] U2 Two | files: y.py')
        self.plan('a', '[ ] U1 One | files: x.py', f'[~] U2 (base x, {T}1) Two | files: y.py', at=t); self.plan('b', f'[~] U1 (base x, {T}5) B | files: x.py', f'[~] U2 (base x, {T}5) B | files: y.py')
        o = self.clash('b', 'u1', 'u2'); self.assertIn('BUSY files x.py: plans/a.md U1', o); self.assertIn('MERGE files y.py: plans/a.md U2', o)

    def test_b_same_unit_started_twice_with_other_files(self):
        t = self.tree('a'); self.plan('a', f'[~] U1 (base x, {T}0) One | files: x.py'); self.plan('a', f'[~] U1 (base x, {T}1) One | files: z.py', at=t)
        self.plan('b', f'[~] U1 (base x, {T}5) B | files: x.py', f'[~] U2 (base x, {T}5) B | files: z.py')
        o = self.clash('b', 'u1', 'u2'); self.assertIn('BUSY files x.py: plans/a.md U1', o); self.assertIn('MERGE files z.py: plans/a.md U1', o)

    def test_c_same_unit_in_two_trees(self):
        t = self.tree('t')
        for when in (f'{T}0', f'{T}1'), (f'{T}0', f'{T}0'):  # the second pair differs in the base only
            self.plan('a', f'[~] U1 (base x, {when[0]}) One | files: x.py'); self.plan('a', f'[~] U1 (base y, {when[1]}) One | files: x.py', at=t)
            both = self.clash('a', 'u1'), self.clash('a', 'u1', at=t)
            for o in both: self.assertIn('BUSY same unit: plans/a.md U1', o)
            self.assertEqual(sorted('your mark is first' in o for o in both), [False, True])

    def test_d_exclusive_resource_in_the_same_plan(self):
        t = self.tree('a'); self.plan('a', f'[~] U1 (base x, {T}0) One | files: x.py | uses: port 3000', '[ ] U2 Two | files: y.py | uses: port 3000')
        self.plan('a', '[ ] U1 One | files: x.py | uses: port 3000', f'[~] U2 (base x, {T}1) Two | files: y.py | uses: port 3000', at=t)
        self.assertIn('BUSY uses port 3000: plans/a.md U1', self.clash('a', 'u2', at=t)); self.assertIn('BUSY uses port 3000: plans/a.md U2', self.clash('a', 'u1'))

    def test_exclusive_resource_blocks_across_trees(self):
        t = self.tree('t'); self.plan('a', f'[~] U1 (base x, {T}0) One | files: x.py | uses: Port-3000', at=t); f = self.plan('b', '[ ] U1 B | files: y.py | uses: port 3000'); old = f.read_bytes()
        o = self.claim('b', 'u1', code=1); self.assertIn('BUSY uses port 3000: plans/a.md U1', o); self.assertIn(f'other worktree: {t.as_posix()}', o); self.assertEqual(f.read_bytes(), old)

    def test_copied_mark_is_one_reservation(self):
        self.plan('a', f'[~] U1 (base x, {T}0) One | files: x.py', '[ ] U2 Two | files: y.py'); self.plan('b', '[ ] U1 B | files: x.py'); self.commit(); t = self.tree('t')
        for at in (self.home, t): self.assertEqual(self.clash('a', 'u1', at=at).strip(), 'U1: clear')
        o = self.clash('b', 'u1'); self.assertEqual(o.count('plans/a.md U1'), 1); self.assertIn('BUSY files x.py', o)
        o = self.clash('b', 'u1', at=t); self.assertEqual(o.count('plans/a.md U1'), 1); self.assertIn('MERGE files x.py', o); self.assertIn('also in this folder', o)

    def test_copied_mark_belongs_where_it_was_made(self):
        t = self.tree('t'); self.plan('a', f'[~] U1 (base x, {T}0) One | files: x.py'); self.commit(); self.plan('a', f'[~] U1 (base x, {T}0) One | files: x.py', at=t)
        self.plan('b', '[ ] U1 B | files: x.py', at=t); self.assertIn('BUSY files x.py', self.clash('b', 'u1', at=t))

    def test_copies_of_a_mark_with_other_files_all_count(self):
        self.plan('a', f'[~] U1 (base x, {T}0) One | files: x.py'); self.commit(); t = self.tree('a'); self.plan('a', f'[~] U1 (base x, {T}0) One | files: x.py, z.py', at=t)
        self.plan('b', '[ ] U1 B | files: z.py'); self.assertIn('files z.py: plans/a.md U1', self.clash('b', 'u1'))

    def test_started_here_finished_there(self):
        t = self.tree('t'); self.plan('a', '[x] U1 One | files: x.py'); self.plan('a', f'[~] U1 (base x, {T}0) One | files: x.py', at=t); self.plan('b', '[ ] U1 B | files: x.py')
        o = self.claim('b', 'u1'); self.assertIn('MERGE files x.py: plans/a.md U1', o); self.assertIn(f'copies of the plan differ: [~] in {t.as_posix()}, [x] in {self.home.as_posix()}', o)
        self.assertIn(f'copies of the plan differ on U1: [~] in {t.as_posix()}, [x] in {self.home.as_posix()}', self.clash('a', 'u1', at=t))

    def test_list_keeps_one_line_per_plan(self):
        t = self.tree('a'); self.plan('a', '[~] U1 One'); self.plan('a', '[ ] U1 One', at=t)
        o = self.py('list'); self.assertEqual(o.count('plans/a.md'), 1); self.assertIn('2 versions across worktrees', o)

    def test_plan_name_with_accents(self):
        self.plan('ação', f'[~] U1 (base x, {T}0) One | files: x.py'); self.commit(); self.plan('b', '[ ] U1 B | files: x.py'); self.assertIn('BUSY files x.py: plans/ação.md U1', self.clash('b', 'u1'))


class Claim(Base):
    def test_marks_one_line(self):
        f = self.plan('a', '[ ] U1 One | files: x.py | after: none', '[ ] U2 Two | files: y.py'); old = f.read_bytes(); o = self.claim('a', 'U1')
        self.assertRegex(o, r'U1: clear, marked \[~\] ' + MARK); self.assertRegex(f.read_text(), r'(?m)^- \[~\] U1 ' + MARK + r' One \| files: x\.py \| after: none$'); self.assertIntact(f, old)
        self.assertNotIn('base none', f.read_text()); self.assertEqual(self.clash('a', 'u1').strip(), 'U1: clear')

    def test_every_other_byte_stays(self):
        f = self.home / 'plans' / 'a.md'; f.parent.mkdir()
        old = b'\xef\xbb\xbf- [ ] **U1** One \xe7\xe3 | files: x.py \t\r\n* [ ]  U2: Two | files: y.py\n\r\n| U3 | x |\r- [ ] U4 (base old, 2025-01-01 10:00) Four\xc2\x85\xe2\x80\xa8 | files: z.py'
        f.write_bytes(old); self.claim('a', 'u1', 'u2', 'u4'); mark = MARK.encode(); new = f.read_bytes()
        self.assertRegex(new, rb'\A\xef\xbb\xbf- \[~\] \*\*U1\*\* ' + mark + rb' One \xe7\xe3 \| files: x.py \t\r\n\* \[~\]  U2 ' + mark + rb': Two \| files: y.py\n\r\n\| U3 \| x \|\r- \[~\] U4 ' + mark + rb' Four\xc2\x85\xe2\x80\xa8 \| files: z.py\Z')

    def test_what_blocks(self):
        self.plan('a', f'[~] U1 (base x, {T}0) One | files: x.py'); f = self.plan('b', '[ ] U1 B | files: x.py', '[ ] U2 B', '[ ] U3 B | files: z.py', '[x] U4 B | files: q', '[!] U5 B | files: q')
        o = self.claim('b', 'u1', 'u2', 'u3', 'u4', 'u5', 'u9', code=1); self.assertIn('BUSY files x.py: plans/a.md U1', o); self.assertIn('no "files:"', o); self.assertIn('already done [x]', o); self.assertIn('blocked [!]', o); self.assertIn('U9 is not in', o)
        self.assertIn('marked in ' + f.as_posix() + ': U3; not marked: U1, U2, U4, U5, U9', o); self.assertEqual(f.read_text().count('[~]'), 1)

    def test_unknown_blocks(self):
        self.plan('a', '[~] U1 Loose'); f = self.plan('b', '[ ] U1 B | files: x.py'); self.assertIn('UNKNOWN', self.claim('b', 'u1', code=1)); self.assertNotIn('[~]', f.read_text())

    def test_merge_and_changed_do_not_block(self):
        t = self.tree('t'); self.plan('a', f'[~] U1 (base x, {T}0) One | files: x.py', at=t); (self.home / 'x.py').write_text('1'); self.plan('b', '[ ] U1 B | files: x.py')
        o = self.claim('b', 'u1'); self.assertIn('U1: look, marked [~]', o); self.assertIn('MERGE files x.py', o); self.assertIn('CHANGED not committed: x.py', o)

    def test_earlier_ids_count_as_taken(self):
        f = self.plan('a', '[ ] U1 One | files: x.py', '[ ] U2 Two | files: x.py', '[ ] U3 Three | files: y.py'); o = self.claim('a', 'u1', 'u2', 'u3', code=1)
        self.assertIn('BUSY files x.py: plans/a.md U1', o); self.assertIn(': U1, U3; not marked: U2', o); self.assertIn('- [ ] U2 Two', f.read_text())

    def test_interrupted_is_not_taken_over(self):
        f = self.plan('a', '[~] U1 (base abc, 2020-01-01 10:00:00) One | files: x.py'); old = f.read_bytes(); self.plan('b', '[ ] U1 B | files: x.py')
        o = self.claim('a', 'u1', code=1); self.assertIn('U1 (base abc, 2020-01-01 10:00:00) One', o); self.assertIn('the user decides', o)
        self.assertIn('2020-01-01 10:00:00', self.claim('b', 'u1', code=1)); self.assertEqual(f.read_bytes(), old)
        f.write_bytes(old.replace(b'[~]', b'[ ]')); self.claim('a', 'u1'); self.assertEqual(f.read_text().count('(base '), 1); self.assertNotIn('2020', f.read_text())  # released

    def test_same_unit_started_in_another_tree(self):
        t = self.tree('t')
        for at in (self.home, t): self.plan('a', '[ ] U1 One | files: x.py', at=at)
        self.claim('a', 'u1', at=t); o = self.claim('a', 'u1', code=1); self.assertIn('BUSY same unit: plans/a.md U1', o); self.assertIn(t.as_posix(), o)

    def test_plan_only_in_another_tree(self):
        t = self.tree('t'); f = self.plan('a', '[ ] U1 One | files: x.py', at=t); o = self.claim('a', 'u1', code=1); self.assertIn('nothing marked', o); self.assertIn(t.as_posix(), o); self.assertNotIn('[~]', f.read_text())

    def test_failed_write_leaves_the_plan_alone(self):
        f = self.plan('a', '[ ] U1 One | files: x.py'); old = f.read_bytes()
        with mock.patch.object(plans.os, 'replace', side_effect=PermissionError('in use')) as r, mock.patch.object(plans.time, 'sleep'):
            with self.assertRaises(PermissionError): plans.put_mark(f, 'U1', 'U1 One | files: x.py', '(base x, 2026)')
            self.assertGreater(r.call_count, 5)
        self.assertIntact(f, old)
        with self.assertRaises(OSError): plans.put_mark(f, 'U1', 'U1 Older text', '(base x, 2026)')
        self.assertIntact(f, old)


class NoGit(Base):
    repo = False

    def test_claim(self):
        f = self.plan('a', '[ ] U1 One | files: x.py'); g = self.plan('b', '[ ] U1 B | files: x.py'); old = g.read_bytes(); self.env['GIT_CEILING_DIRECTORIES'] = str(self.root)
        self.assertIn('(base none, ', self.claim('a', 'u1')); self.assertIn('[~] U1 (base none, ', f.read_text()); self.assertIn('BUSY', self.claim('b', 'u1', code=1)); self.assertEqual(g.read_bytes(), old)


class Race(Base):
    """Real processes, started together."""
    def race(self, *calls):
        ps = [self.start('claim', *a, at=at) for a, at in calls]; outs = [p.communicate(timeout=90) for p in ps]
        for o, e in outs: self.assertNotIn('Traceback', e)
        return [p.returncode for p in ps], outs

    def test_same_unit(self):
        t = self.tree('t')
        for turn in range(20):
            fs = [self.plan('a', '[ ] U1 One | files: x.py', '[ ] U2 Two | files: y.py', at=at) for at in (self.home, t)]; old = fs[0].read_bytes()
            codes, outs = self.race((('a', 'u1'), None), (('a', 'u1'), t if turn % 2 else None))  # the same copy, then two worktrees
            self.assertEqual(sorted(codes), [0, 1], outs); self.assertEqual(sum(f.read_bytes().count(b'[~]') for f in fs), 1)
            for f in fs: self.assertIntact(f, old)

    def test_two_plans_on_one_file(self):
        for _ in range(20):
            fs = [self.plan(n, '[ ] U1 One | files: x.py') for n in 'ab']; old = [f.read_bytes() for f in fs]; codes, outs = self.race((('a', 'u1'), None), (('b', 'u1'), None))
            self.assertEqual(sorted(codes), [0, 1], outs); self.assertEqual([b'[~]' in f.read_bytes() for f in fs], [c == 0 for c in codes])
            for f, o in zip(fs, old): self.assertIntact(f, o)

    def test_different_units_of_one_plan(self):
        for _ in range(20):
            f = self.plan('a', '[ ] U1 One | files: x.py', '[ ] U2 Two | files: y.py'); old = f.read_bytes(); codes, outs = self.race((('a', 'u1'), None), (('a', 'u2'), None))
            self.assertEqual(codes, [0, 0], outs); self.assertEqual(f.read_bytes().count(b'[~]'), 2); self.assertIntact(f, old)

    def test_lock(self):
        """Shared by the worktrees, bounded, and free again when its holder is killed."""
        t = self.tree('t'); f = self.plan('a', '[ ] U1 One | files: x.py')
        hold = 'import sys, time; sys.path.insert(0, sys.argv[1]); import plans\nwith plans.lock("."): print("held", flush=True); time.sleep(120)'
        p = subprocess.Popen([sys.executable, '-c', hold, str(PLANS.parent)], cwd=t, env=self.env, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(p.stdout.readline().strip(), 'held'); q = self.start('claim', 'a', 'u1'); time.sleep(1.5); self.assertIsNone(q.poll()); self.assertNotIn('[~]', f.read_text())
            with mock.patch.object(tempfile, 'tempdir', str(self.temp)), self.assertRaises(SystemExit) as e:
                with plans.lock(self.home, wait=.2): pass
            self.assertIn('nothing marked', str(e.exception))
        finally: p.kill(); p.wait(); p.stdout.close()
        out, err = q.communicate(timeout=30); self.assertEqual(q.returncode, 0, out + err); self.assertIn('[~]', f.read_text())


if __name__ == '__main__':
    unittest.main()
