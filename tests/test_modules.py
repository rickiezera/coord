"""plans.py split into modules: the command line, the imports and the installed copy."""
import pathlib, subprocess, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_coord import PLANS, ROOT, Base


class Modules(Base):
    def setUp(self):
        super().setUp(); self.cmd = f'"{pathlib.Path(sys.executable).as_posix()}" -c "raise SystemExit(3)"'

    def test_run_option_before_or_after_the_command(self):
        for a in (('run', self.cmd, '--tail', '2'), ('run', '--tail', '2', self.cmd), ('--tail', '2', 'run', self.cmd), ('run', '--tail=2', self.cmd)):
            self.assertIn('exit 3', self.py(PLANS, *a, code=3), a)

    def test_run_keeps_quotes_and_dashes(self):
        self.assertIn('\na  b\n', self.py(PLANS, 'run', 'echo "a  b"'))
        self.py(PLANS, 'run', '--no-such-option x', code=2)  # reaches the shell, which rejects it
        self.assertIn('exit 0', self.py(PLANS, 'run', '--', 'true'))

    def test_usage_errors(self):
        for a in ((), ('nope',), ('clash',), ('clash', 'p'), ('claim', 'p'), ('run', 'echo', 'a'), ('run', 'echo', '-n'), ('list', 'a', 'b'), ('help', 'a', 'b'), ('cost', 'a', 'b'), ('run', '--tail', 'x', 'true')):
            self.py(PLANS, *a, code=2)
        r = self.stderr('run', 'echo', 'a'); self.assertIn('put the command in quotes', r)

    def stderr(self, *a):
        return subprocess.run([sys.executable, str(PLANS), *a], capture_output=True, text=True, cwd=self.home, env=self.env).stderr

    def test_help_shows_the_docstring(self):
        for a in (('--help',), ('-h',), ('run', '--help'), ('cost', '-h')):
            self.assertIn('Support for /coord', self.py(PLANS, *a), a)

    def test_cost_options(self):
        self.assertIn('with /coord: 0 sessions', self.py(PLANS, 'cost', '--days', '1', '--project', 'x'))
        self.assertIn('with /coord: 0 sessions', self.py(PLANS, '--days', '1', 'cost'))
        self.py(PLANS, 'cost', 'unknown', code=1)

    def test_project_files_do_not_shadow_the_modules(self):
        for n in ('logs.py', 'usage.py'): (self.home / n).write_text('raise SystemExit(9)')
        for env in ({}, {'PYTHONPATH': str(self.home)}, {'PYTHONPATH': str(self.home), 'PYTHONSAFEPATH': '1'}):
            self.assertIn('exit 0', self.py(PLANS, 'run', 'true', **env)); self.py(PLANS, 'cost', 'unknown', code=1, **env)

    def test_installed_copy(self):
        self.py(ROOT / 'install.py', 'claude'); c = self.home / '.claude' / 'skills' / 'coord'
        for n in ('plans.py', 'logs.py', 'usage.py'): self.assertTrue((c / n).exists(), n)
        env = dict(PYTHONDONTWRITEBYTECODE='')  # plans.py itself has to keep the folder clean
        self.assertIn('/coord plan <request>', self.py(c / 'plans.py', 'help', **env))
        self.assertIn('no plan with open work', self.py(c / 'plans.py', 'list', **env))
        self.assertIn('exit 0', self.py(c / 'plans.py', 'run', 'true', **env))
        self.assertFalse(list(c.rglob('__pycache__'))); self.assertIn('up to date', self.py(ROOT / 'install.py', 'claude'))


if __name__ == '__main__':
    unittest.main()
