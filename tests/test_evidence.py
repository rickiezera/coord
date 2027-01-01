"""verify and evidence: a test result recorded under a unit, and when it stops holding."""
import json, os, pathlib, subprocess, sys, time, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_concurrency import Base as Trees
import evidence, parse

PASS = f'"{pathlib.Path(sys.executable).as_posix()}" -c "print(1)"'
FAIL = f'"{pathlib.Path(sys.executable).as_posix()}" -c "raise SystemExit(3)"'


def py(code): return f'"{pathlib.Path(sys.executable).as_posix()}" -c "{code}"'


def unit(i, files, after='none', state=' ', check='it works'): return f'- [{state}] {i} Goal | files: {files} | after: {after} | check: {check}'


class Base(Trees):
    def setUp(self):
        super().setUp()
        for n in ('a.py', 'b.py', 'src/c.py', 'src/d.py'): self.put(n, 'one\ntwo\n')
        self.plan = self.home / 'plans' / 'p.md'
        self.units(unit('U1', 'a.py', state='x'), unit('U2', 'b.py', 'U1'), unit('U3', 'src/, new/*.py', 'U2'))

    def put(self, name, text):
        f = self.home / name; f.parent.mkdir(parents=True, exist_ok=True); f.write_bytes(text.encode()); return f

    def units(self, *lines): self.put('plans/p.md', '## S1: a\n' + ''.join(l + '\n' for l in lines) + '**Stop: see**\n')

    def call(self, *a, code=0, at=None):
        p = self.start(*a, at=at); out, err = p.communicate(timeout=120); self.assertEqual(p.returncode, code, out + err); return out + err

    def verify(self, i, cmd=PASS, code=0, at=None): return self.call('verify', 'p', i, '--cmd', cmd, code=code, at=at)

    def status(self, *ids):
        d = json.loads(self.call('evidence', 'p', *ids, '--json')); self.assertEqual((d['format'], d['command']), (1, 'evidence')); return {u['id']: u for u in d['units']}

    def state(self, i): return self.status(i)[i]['status']

    def lines(self): return [l for l in self.plan.read_text(encoding='utf-8').split('\n') if 'evidence:' in l]


class Record(Base):
    def test_line_is_replaced_and_failure_keeps_its_exit_code(self):
        self.units(unit('U1', 'a.py') + '\n  - a note of mine\n  - evidence: looked at it', unit('U2', 'b.py'))
        self.assertIn('U1 runs:', self.verify('u1', FAIL, code=3)); self.assertEqual(self.state('U1'), 'failed')
        self.verify('U1')
        text = self.plan.read_text(encoding='utf-8').split('\n')
        self.assertRegex(text[2], r'^  - evidence: pass \| exit 0 \| rev \w+(\+changes)? \| files [0-9a-f]{12} \| \d{4}-\d\d-\d\d \d\d:\d\d:\d\d \| ')
        self.assertEqual(text[3:5], ['  - a note of mine', '  - evidence: looked at it']); self.assertEqual(len(self.lines()), 2)
        got = self.status(); self.assertEqual((got['U1']['status'], got['U2']['status'], got['U1']['record']['cmd']), ('valid', 'none', PASS))
        self.assertIn('no evidence: U2', self.call('evidence'))
        self.assertNotIn('evidence', self.call('list', 'p')); self.assertIn('U2', self.call('ready', 'p')); self.assertIn('marked [~]', self.call('claim', 'p', 'u2'))

    def test_bytes_kept(self):
        for bom, end, last in ((b'\xef\xbb\xbf', b'\r\n', b'\r\n'), (b'', b'\n', b'')):
            before = bom + end.join([b'## S1', unit('U1', 'a.py').encode(), '  - nota ção'.encode() + b'\xff', unit('U2', 'b.py').encode()]) + last
            self.plan.write_bytes(before)
            for i in ('U2', 'U1', 'U2'): self.verify(i)
            kept = [l for l in self.plan.read_bytes().split(end) if b'- evidence:' not in l]
            self.assertEqual(end.join(kept) + (b'' if last or not kept[-1] else b''), before)
            self.assertEqual(self.plan.read_bytes().count(b'- evidence:'), 2); self.assertEqual(self.plan.read_bytes().count(b'\r'), before.count(b'\r') + (2 if end == b'\r\n' else 0))

    def test_unit_in_a_code_block_is_left_alone(self):
        self.units('```', unit('U1', 'a.py'), '```', unit('U1', 'b.py'))
        self.verify('U1'); text = self.plan.read_text(encoding='utf-8').split('\n'); self.assertIn('evidence:', text[5]); self.assertEqual(len(self.lines()), 1)

    def test_commands_round_trip_and_secrets_are_masked(self):
        for cmd in ('a | b `c` | d', '"C:/x y/t.exe" -q', 'one\ntwo', ' padded ', 'echo ü'):
            line = '  - evidence: pass | exit 0 | rev none | files abc | 2027-01-01 00:00:00 | ' + evidence.encode(cmd)
            self.assertNotIn('\n', line); self.assertEqual(evidence.recorded(parse.parse(f'- [ ] U1 x\n{line}\n').units[0])['cmd'], cmd)
        for cmd in ('TOKEN=abc123 run', 'x --password abc123', 'x --api-key="abc123"', "curl -H 'Authorization: Bearer abc123456789' u", 'git clone https://me:abc123@host/r',
                    'curl -u me:abc123 u', '$env:MY_SECRET = "abc123"; run'):
            self.assertNotIn('abc123', evidence.mask(cmd)); self.assertIn('***', evidence.mask(cmd))
        for cmd in ('python -m unittest tests/test_auth.py', 'pytest -k "author == 1"', 'TOKEN=$TOKEN run'): self.assertEqual(evidence.mask(cmd), cmd)
        self.verify('U1', PASS + ' --token abc123'); self.assertNotIn('abc123', self.plan.read_text(encoding='utf-8'))

    def test_check_used_only_when_it_is_a_command(self):
        for text in ('suite completa', 'make sure it works', 'python -m unittest tests/x.py; covers errors', 'npm test and look at the page', 'run `x` twice', None):
            self.assertIsNone(evidence.command_of(text), text)
        for text in ('python -m unittest tests/x.py tests/y.py', 'npm run my-lint', 'cargo test', 'go test ./...', 'pytest'): self.assertEqual(evidence.command_of(text), text)
        self.assertEqual(evidence.command_of('`echo a | cat`'), 'echo a | cat')
        marker = self.home / 'ran'
        self.units(unit('U1', 'a.py', check='touch ran and then look'), unit('U2', 'b.py', check=f'`{py("print(42)")}`'))
        self.assertIn('--cmd', self.call('verify', 'p', 'U1', code=2)); self.assertFalse(marker.exists()); self.assertEqual(self.lines(), [])
        self.assertIn('U2 runs its check: ', self.call('verify', 'p', 'U2')); self.assertEqual(self.state('U2'), 'valid')

    def test_not_found_and_no_files(self):
        self.call('evidence', 'nothing', code=2); self.call('evidence', 'p', 'U9', code=2); self.call('verify', 'p', 'U9', '--cmd', PASS, code=2)
        self.units('- [ ] U1 Goal | after: none'); self.assertIn('files', self.verify('U1', code=2))

    def test_parallel_verifies_are_all_recorded(self):
        self.units(*(unit(f'U{i}', f'f{i}.py') for i in range(1, 7)))
        runs = [self.start('verify', 'p', f'U{i}', '--cmd', py('import time; time.sleep(1)')) for i in range(1, 7)]
        for p in runs: out, err = p.communicate(timeout=120); self.assertEqual(p.returncode, 0, out + err)
        self.assertEqual(len(self.lines()), 6); self.assertEqual({u['status'] for u in self.status().values()}, {'valid'})


class Stale(Base):
    def test_own_files_only(self):
        self.verify('U3'); self.put('a.py', 'changed\n'); self.put('other.py', 'x\n'); self.assertEqual(self.state('U3'), 'valid')
        for change in (lambda: self.put('src/c.py', 'changed\n'), lambda: (self.home / 'src/d.py').unlink(), lambda: self.put('src/e.py', 'new\n'), lambda: self.put('new/f.py', 'new\n')):
            self.verify('U3'); self.assertEqual(self.state('U3'), 'valid'); change(); self.assertEqual(self.state('U3'), 'stale')

    def test_ignored_files_and_caches_do_not_count_unless_named(self):
        self.put('.gitignore', '*.out\n'); self.verify('U3'); self.put('src/x.out', '1'); self.put('src/__pycache__/c.pyc', '1'); self.assertEqual(self.state('U3'), 'valid')
        self.units(unit('U1', 'src/x.out')); self.verify('U1'); self.put('src/x.out', '2'); self.assertEqual(self.state('U1'), 'stale')

    def test_commit_and_line_endings(self):
        self.put('src/c.py', 'mine\nnew\n'); self.verify('U3'); self.assertIn('+changes |', self.lines()[0]); self.commit(); self.assertEqual(self.state('U3'), 'valid')
        self.put('src/c.py', 'mine\r\nnew\r\n'); self.assertEqual(self.state('U3'), 'valid')
        self.put('src/c.py', 'mine\nnew\n'); self.verify('U3'); self.put('src/d.py', 'later\n'); self.commit(); got = self.status('U3')['U3']
        self.assertEqual((got['status'], got['changed']), ('stale', ['src/d.py'])); self.assertIn('src/d.py', got['why'])

    def test_change_during_the_run(self):
        out = self.verify('U1', py("open('a.py', 'w').write('z')")); self.assertIn('changed while the command ran', out)
        self.assertIn('files changed-during-run |', self.lines()[0]); self.assertEqual(self.state('U1'), 'stale')

    def test_runs_from_the_tree_root_and_the_plan_never_counts(self):
        self.units(unit('U1', 'plans/, a.py')); sub = self.home / 'src'
        self.verify('U1', py("open('a.py').read()"), at=sub); self.assertEqual(self.state('U1'), 'valid')
        self.plan.write_bytes(self.plan.read_bytes() + b'more\n'); self.assertEqual(self.state('U1'), 'valid')

    def test_dependency_note(self):
        self.verify('U3'); got = self.status('U3')['U3']; self.assertEqual(got['notes'], [])
        self.put('a.py', 'changed\n'); got = self.status('U3')['U3']; self.assertEqual((got['status'], got['notes']), ('valid', ['a dependency changed: U1']))

    def test_doctor(self):
        def found(): return {f['code']: f for f in json.loads(self.call('doctor', 'p', '--json'))['findings'] if 'evidence' in f['code']}
        self.units(unit('U1', 'a.py', state='x'), unit('U2', 'b.py', state='x')); self.assertEqual(found(), {})
        self.verify('U1'); self.assertEqual({k: f['severity'] for k, f in found().items()}, dict(no_evidence='info'))
        self.put('a.py', 'changed\n'); self.assertEqual((found()['evidence_stale']['severity'], found()['evidence_stale']['unit']), ('warning', 'U1'))
        self.verify('U1', FAIL, code=3); self.assertEqual(found()['evidence_failed']['severity'], 'warning')

    def test_many_files(self):
        for i in range(3000): self.put(f'big/{i % 30}/{i}.txt', f'{i}\n')
        tree = evidence.Tree(self.home); t = time.monotonic(); names = tree.match(['big'], 'plans/p.md'); tree.state(names)
        self.assertEqual(len(names), 3000); self.assertLess(time.monotonic() - t, 6)  # about 1 s; room for a loaded machine


class NoCommitsNoGit(Base):
    def check(self):
        self.verify('U3'); self.assertIn('| rev none |', self.lines()[0]); self.assertEqual(self.state('U3'), 'valid')
        self.put('src/c.py', 'one\r\ntwo\r\n'); self.assertEqual(self.state('U3'), 'valid')
        self.put('src/c.py', 'changed\n'); self.assertEqual((self.state('U3'), self.status('U3')['U3']['why']), ('stale', 'its files changed'))
        self.verify('U3'); self.put('new/f.py', 'x'); self.assertEqual(self.state('U3'), 'stale')

    def fresh(self, init):
        import shutil, stat
        def force(f, path, _): os.chmod(path, stat.S_IWRITE); f(path)
        shutil.rmtree(self.home / '.git', onerror=force)
        if init: subprocess.run(['git', '-C', str(self.home), 'init', '-q'], check=True, capture_output=True)

    def test_no_commit(self): self.fresh(True); self.check()

    def test_no_git(self): self.fresh(False); self.check()


if __name__ == '__main__':
    unittest.main()
