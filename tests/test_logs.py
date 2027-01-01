"""run condensing, the logs command and the optional RTK."""
import os, pathlib, re, subprocess, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_coord import PLANS, Base

PY = f'"{pathlib.Path(sys.executable).as_posix()}"'


class Logs(Base):
    def setUp(self):
        super().setUp(); self.tmp = self.home.parent / 'temp dir'; self.tmp.mkdir()
        self.env.update(TEMP=str(self.tmp), TMP=str(self.tmp), TMPDIR=str(self.tmp), PYTHONIOENCODING='')

    def run_script(self, body, *opts, code=0):
        (self.home / 's.py').write_text(body, encoding='utf-8')
        return self.py(PLANS, 'run', f'{PY} s.py', *opts, code=code)

    def path(self, out):
        return pathlib.Path(re.search(r'(?:full output|\(not raw\)): (.+)', out)[1])

    def logs(self, *a, code=0):
        return self.py(PLANS, 'logs', *a, code=code)


class Condense(Logs):
    def test_raw_bytes_and_exit_code(self):
        data = b'a\r\nb\rc\r\n\xff\xfe bad\x1b[31m red\x00\nno newline'
        o = self.run_script(f'import sys; sys.stdout.buffer.write({data!r}); sys.exit(7)', code=7)
        self.assertIn('exit 7', o); self.assertEqual(self.path(o).read_bytes(), data)
        self.assertEqual(self.path(o).parent, self.tmp / 'coord'); self.assertIn('no newline', o)

    def test_short_output_is_whole(self):
        o = self.run_script("for i in range(25): print('row', i)")
        for i in range(25): self.assertIn(f'\nrow {i}\n', o)

    def test_traceback(self):
        o = self.run_script("import traceback\nfor i in range(100): print('step', i)\ndef pay():\n    raise ValueError('card 42 declined')\ntry: pay()\nexcept Exception: traceback.print_exc(file=sys.stdout)\nfor i in range(100): print('cleanup', i)\nraise SystemExit(1)".replace('import traceback', 'import sys, traceback'), code=1)
        self.assertRegex(o, r'line \d+:   File ".*s\.py", line 4, in pay'); self.assertIn("raise ValueError('card 42 declined')", o)
        self.assertIn('ValueError: card 42 declined', o); self.assertLess(len(o.splitlines()), 20)

    def test_assertion_detail(self):
        o = self.run_script("for i in range(40): print('.')\nprint('    def test_x():')\nprint('>       assert total == 3')\nprint('E       assert 2 == 3')\nprint('pay_test.py:9: AssertionError')\nfor i in range(40): print('out', i)\nraise SystemExit(1)", code=1)
        self.assertIn('line 43: E       assert 2 == 3', o); self.assertIn('pay_test.py:9: AssertionError', o)

    def test_success_is_quiet(self):
        o = self.run_script("for i in range(30): print('x', i)\nfor s in ['0 errors, 0 failed', 'no warnings', 'built src/error-handling.js', 'Failed: 0', 'test_a ... ok']: print(s)\nfor i in range(30): print('y', i)")
        self.assertNotIn('  line ', o)

    def test_errors_before_warnings_within_budget(self):
        o = self.run_script("import string\nfor c in string.ascii_lowercase: print('warning: unused', c)\nfor i in range(9): print('.', i)\nprint('error: link step broke')\nfor c in string.ascii_lowercase: print('warning: other', c)\nraise SystemExit(2)", code=2)
        self.assertIn('error: link step broke', o); self.assertIn('other kinds', o); self.assertLess(len(o.splitlines()), 30)

    def test_failure_without_match_has_a_longer_end(self):
        o = self.run_script("for i in range(60): print('item', i)\nraise SystemExit(4)", code=4)
        self.assertIn('item 45', o); self.assertNotIn('item 44', o)

    def test_repeats_and_progress(self):
        o = self.run_script("import sys\nfor i in range(40): print('.', i)\nfor i in range(30): print('waiting')\nsys.stdout.write(''.join(f'\\r{i}%' for i in range(101)) + '\\n')")
        self.assertIn('waiting  (x30)', o); self.assertIn('  100%', o); self.assertNotIn('99%', o)

    def test_error_redrawn_by_progress_bar_stays(self):
        o = self.run_script("import sys\nfor i in range(40): print('.', i)\nsys.stdout.write('10%\\rerror: disk full\\r100%\\n')\nfor i in range(40): print(',', i)\nraise SystemExit(1)", code=1)
        self.assertIn('error: disk full', o)

    def test_very_long_line(self):
        o = self.run_script("for i in range(30): print('.', i)\nprint('a' * 3000000 + ' fatal: NEEDLE ' + 'b' * 100)")
        self.assertIn('31 lines', o); self.assertLess(len(o), 3000)
        o = self.logs('last', 'needle'); self.assertIn('line 31: ', o); self.assertIn('NEEDLE', o); self.assertLess(len(o), 600)

    def test_same_second_runs_do_not_overwrite(self):
        code = f'import sys; sys.path.insert(0, {str(PLANS.parent)!r}); import logs, time; time.strftime = lambda *a: "same"; [logs.run("echo " + x, 5) for x in sys.argv[1:]]'
        procs = [subprocess.Popen([sys.executable, '-c', code, a, b], stdout=subprocess.PIPE, cwd=self.home, env=self.env) for a, b in (('a', 'b'), ('c', 'd'))]
        for p in procs: p.communicate(); self.assertEqual(p.returncode, 0)
        self.assertEqual(sorted(f.read_text().strip() for f in (self.tmp / 'coord').glob('*.log')), list('abcd'))


class Search(Logs):
    def setUp(self):
        super().setUp()
        self.out = self.run_script("for i in range(1, 51): print('row', i, 'Apple' if i % 10 == 0 else 'a.c' if i == 7 else '')\nraise SystemExit(3)", code=3)

    def test_listing_and_sidecar(self):
        o = self.logs(); self.assertIn('50 lines, exit 3', o); self.assertIn('s.py', o); self.assertIn('.json', o)
        side = self.path(self.out).with_suffix('.json')
        if os.name != 'nt':
            for f in (side, self.path(self.out)): self.assertEqual(f.stat().st_mode & 0o777, 0o600)
        self.assertTrue(side.exists()); self.assertIn('exit 3, 50 lines', self.logs('last'))

    def test_literal_regex_and_limits(self):
        o = self.logs('last', 'apple'); self.assertIn('line 10: row 10 Apple', o); self.assertEqual(o.count('  line '), 5)
        o = self.logs('last', 'apple', '--max', '2'); self.assertEqual(o.count('  line '), 2); self.assertIn('3 more matching', o)
        self.assertIn('not found', self.logs('last', 'r.w', code=1))
        self.assertIn('row 7 a.c', self.logs('last', r'a\.c$', '--regex'))
        self.assertIn('invalid regex', subprocess.run([sys.executable, str(PLANS), 'logs', 'last', '(', '--regex'], capture_output=True, text=True, env=self.env, cwd=self.home).stderr)
        self.logs('last', '(', '--regex', code=2); self.logs('last', 'x', '--lines', 'q', code=2); self.logs('last', 'x', '--max', '0', code=2)

    def test_context_and_range(self):
        for a in (('last', 'row 20 ', '--context', '1'), ('--context', '1', 'last', 'row 20 '), ('--context=1', 'last', 'row 20 ')):
            o = self.logs(*a); self.assertIn('line 19- row 19', o); self.assertIn('line 20: row 20', o); self.assertIn('line 21- row 21', o); self.assertNotIn('row 22', o)
        o = self.py(PLANS, '--context', '1', 'logs', 'last', 'row 20 '); self.assertIn('line 21-', o)
        o = self.logs('last', '--lines', '3-4'); self.assertIn('line 3: row 3', o); self.assertIn('line 4: row 4', o); self.assertEqual(o.count('  line '), 2)
        self.assertEqual(self.logs('last', 'apple', '--lines', '11-30').count('  line '), 2)
        self.logs('last', '--lines', '60-70', code=1)

    def test_which_log(self):
        name = self.path(self.out).name
        for which in (name, name[:-6], str(self.path(self.out))): self.assertIn('row 10', self.logs(which, 'row 10 '))
        self.assertIn('no such log', self.logs('zzz', 'x', code=1))
        (self.home / 'other.txt').write_text('outside\n', encoding='utf-8')
        self.assertIn('outside', self.logs('./other.txt', 'out')); self.logs('../nothing.log', 'x', code=1)
        self.assertTrue(self.path(self.out).exists())


# a stand-in for RTK: `gain` answers as the real one would, anything else is filtered to its first line
FAKE = '''import pathlib, subprocess, sys
pathlib.Path(__file__).with_name('calls').open('a').write(' '.join(sys.argv[1:]) + '\\n')
if sys.argv[1] == 'gain': sys.exit(0 if GAIN else 2)
r = subprocess.run(sys.argv[1:], capture_output=True)
print('filtered:', r.stdout.decode().splitlines()[0]); sys.exit(r.returncode)
'''


class Rtk(Logs):
    def install(self, gain=True):
        d = self.home.parent / 'bin'; d.mkdir()
        (d / 'fake.py').write_text(FAKE.replace('GAIN', str(gain)), encoding='utf-8')
        if os.name == 'nt': (d / 'rtk.cmd').write_text(f'@{PY} "%~dp0fake.py" %*\n')
        else: (d / 'rtk').write_text(f'#!/bin/sh\nexec {PY} "$(dirname "$0")/fake.py" "$@"\n'); (d / 'rtk').chmod(0o755)
        self.env['PATH'] = str(d) + os.pathsep + self.env['PATH']
        self.calls = d / 'calls'
        (self.home / 's.py').write_text("print('one')\nprint('two')\nraise SystemExit(5)", encoding='utf-8')

    def test_used_when_it_works(self):
        self.install()
        for a in (('--rtk', f'{PY} s.py'), (f'{PY} s.py', '--rtk')):
            o = self.py(PLANS, 'run', *a, code=5)
            self.assertIn('filtered: one', o); self.assertIn('filtered by rtk (not raw)', o); self.assertNotIn('\ntwo', o)
        self.assertIn('rtk-filtered', self.logs())

    def test_not_looked_up_without_the_option(self):
        self.install()
        self.assertIn('full output', self.py(PLANS, 'run', f'{PY} s.py', code=5)); self.assertFalse(self.calls.exists())

    def test_wrong_program(self):
        self.install(gain=False)
        o = self.py(PLANS, 'run', '--rtk', f'{PY} s.py', code=5)
        self.assertIn('rtk not used: not installed', o); self.assertIn('full output', o); self.assertIn('\ntwo\n', o)

    def test_shell_syntax_runs_normally(self):
        self.install()
        for cmd in ('echo a | cat', 'echo a > f && cat f', 'echo a; true', 'echo $(echo a)', 'X=a sh -c "echo a"'):
            o = self.py(PLANS, 'run', '--rtk', cmd)
            self.assertIn('only for a single simple command', o); self.assertIn('\na\n', o)
        self.assertFalse(self.calls.exists())
        self.assertIn('filtered: a; b', self.py(PLANS, 'run', '--rtk', 'echo "a; b"'))

    def test_absent(self):
        self.env['PATH'] = os.pathsep.join(d for d in self.env['PATH'].split(os.pathsep) if not any(pathlib.Path(d, n).exists() for n in ('rtk', 'rtk.exe', 'rtk.cmd', 'rtk.bat')))
        self.assertIn('rtk not used', self.py(PLANS, 'run', '--rtk', 'echo hi'))


if __name__ == '__main__':
    unittest.main()
