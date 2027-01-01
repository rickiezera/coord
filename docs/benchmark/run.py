"""Benchmark harness: plain chat (A) against coord v1.1.0 (B) and coord v2 (C), Codex only. Resumable.

python run.py WORK V1_SKILL V2_SKILL [--pilot] [--only task-cond-rep ...]
WORK: folder for projects and logs. V1_SKILL, V2_SKILL: the two skills/coord folders.
Writes WORK/results.jsonl (WORK/pilot.jsonl with --pilot), one line per finished run.
"""
import argparse, concurrent.futures, hashlib, json, os, pathlib, re, shutil, subprocess, sys, threading, time

import tasks

MODEL, EFFORT, LIMIT, WORKERS, REPS, RUN_SESSIONS = 'gpt-6.3-astra', 'medium', 2400, 3, 3, 3
APPROVE = 'All approval Stops of this plan are approved in advance; I will review everything at the end. Do not wait for me and do not ask me questions.'
HOME = pathlib.Path.home()
CODEX = sorted(HOME.glob('.vscode/extensions/openai.chatgpt-*/bin/windows-x86_64/codex.exe'))[-1]
NOUSER = 'skills.config=[{path="%s",enabled=false}]' % (HOME / '.agents/skills/coord/SKILL.md').as_posix()
OUTSIDE = re.compile(r'rate.?limit|usage limit|\b429\b|quota|too many requests|at capacity|overloaded|service unavailable|stream disconnected', re.I)
LIMITED = re.compile(r'hit your usage limit|"usage_limit|rate_limit_exceeded', re.I)
LOCK = threading.Lock()


class Invalid(Exception):
    """Something outside the product broke the run."""


class Run:
    def __init__(self, a, task, cond, rep):
        self.a, self.task, self.cond, self.rep = a, task, cond, rep
        self.id = '%s-%s-%d' % (task, cond, rep)
        self.dir = a.work / 'w' / hashlib.sha1((self.id + str(a.pilot)).encode()).hexdigest()[:8]
        self.proj = self.dir / 'proj'
        self.sessions = []

    def setup(self):
        if self.dir.exists():
            shutil.rmtree(self.dir, onerror=lambda f, p, e: (os.chmod(p, 0o700), f(p)))
        tasks.write(tasks.TASKS[self.task]['files'], self.proj)
        tasks.write({'.gitignore': '__pycache__/\n'}, self.proj)
        if self.cond != 'A':
            shutil.copytree(self.a.v1 if self.cond == 'B' else self.a.v2, self.proj / '.agents/skills/coord', ignore=shutil.ignore_patterns('__pycache__'))
        for cmd in (['init', '-q'], ['add', '-A'], ['-c', 'user.name=bench', '-c', 'user.email=bench@example.org', 'commit', '-qm', 'base']):
            subprocess.run(['git', *cmd], cwd=self.proj, check=True, capture_output=True)
        (self.dir / 'tmp').mkdir()

    def session(self, kind, prompt, resume=None):
        n = len(self.sessions) + 1
        common = ['--json', '-c', NOUSER, '-c', 'model="%s"' % MODEL, '-c', 'model_reasoning_effort="%s"' % EFFORT, '-o', str(self.dir / ('%d.last' % n))]
        cmd = [str(CODEX), 'exec']
        cmd += ['resume', *common, '-c', 'sandbox_mode="workspace-write"', resume, prompt] if resume else [*common, '-s', 'workspace-write', '-C', str(self.proj), prompt]
        env = {k: v for k, v in os.environ.items() if not k.startswith(('CLAUDE', 'CODEX_'))}
        env.update(TEMP=str(self.dir / 'tmp'), TMP=str(self.dir / 'tmp'))
        out, err = self.dir / ('%d.jsonl' % n), self.dir / ('%d.err' % n)
        start, late = time.time(), False
        with open(out, 'wb') as o, open(err, 'wb') as e:
            p = subprocess.Popen(cmd, cwd=self.proj, env=env, stdin=subprocess.DEVNULL, stdout=o, stderr=e)
            try:
                p.wait(timeout=LIMIT)
            except subprocess.TimeoutExpired:
                late = True
                subprocess.run(['taskkill', '/T', '/F', '/PID', str(p.pid)], capture_output=True)
                p.wait()
        events = []
        for line in out.read_text(encoding='utf-8', errors='replace').splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
        thread = next((j['thread_id'] for j in events if j.get('type') == 'thread.started'), resume)
        failed = [json.dumps(j) for j in events if j.get('type') in ('turn.failed', 'error')]
        s = dict(kind=kind, seconds=round(time.time() - start), exit=p.returncode, timeout=late, thread=thread, failed=len(failed),
                 completed=any(j.get('type') == 'turn.completed' for j in events))
        self.sessions.append(s)
        raw = out.read_text(encoding='utf-8', errors='replace') + err.read_text(encoding='utf-8', errors='replace')
        if LIMITED.search(raw):  # a limit hit inside an agent or a review leaves the session "completed"
            raise Invalid('usage limit')
        if not late and not s['completed']:
            why = ' '.join(failed) + err.read_text(encoding='utf-8', errors='replace')[-3000:]
            if OUTSIDE.search(why) or not thread:
                raise Invalid(why[-300:])
        return s

    def plan(self):
        for f in sorted(self.proj.rglob('*.md'), key=lambda f: f.stat().st_mtime, reverse=True):
            if '.agents' not in f.parts and re.search(r'(?m)^\s*- \[.\] U\d', f.read_text(encoding='utf-8', errors='replace')):
                return f

    def grade(self):
        old, hidden = tasks.grade(self.task, self.proj, self.a.work)
        return dict(suite=old, hidden=hidden, approved=sum(hidden.values()) if old else 0)

    def execute(self):
        self.setup()
        start, request, name = time.time(), tasks.request(self.task), None
        if self.cond == 'A':
            main = self.session('work', request)['thread']
        else:
            self.session('plan', '$coord plan ' + request)
            f = self.plan()
            name = f and f.stem
            for _ in range(RUN_SESSIONS if f else 0):
                s = self.session('run', '$coord run %s all. %s' % (name, APPROVE))
                f = self.plan()
                if s['timeout'] or not f or not re.search(r'(?m)^\s*- \[[ ~]\] U\d', f.read_text(encoding='utf-8', errors='replace')):
                    break
        first = self.grade()
        final, forced = first, self.a.pilot and self.a.force
        if first['approved'] < len(first['hidden']) or forced:
            titles = ['%s (%s)' % (i, t) for i, t, _, _ in tasks.TASKS[self.task]['features'] if not first['hidden'][i] or forced]
            text = 'An independent acceptance check still fails for these requirements: %s.' % ', '.join(titles)
            if not first['suite']:
                text += ' The existing test suite fails too.'
            text += ' Please fix them. Do not ask me questions.'
            if self.cond == 'A':
                self.session('rework', text, resume=main)
            elif name:
                self.session('rework', '$coord fix %s %s Pick the unit or units concerned.' % (name, text))
            final = self.grade()
        row = dict(id=self.id, task=self.task, condition=self.cond, rep=self.rep, plan=bool(name) if self.cond != 'A' else None,
                   features=len(first['hidden']), first=first, final=final, wall_seconds=sum(s['seconds'] for s in self.sessions))
        row.update(self.measure(start))
        return row

    def measure(self, start):
        """Copies only this run's session logs to a mirror and reads them with the skill's cost command."""
        mirror = self.dir / 'codex'
        want = os.path.normcase(str(self.proj))
        for f in (HOME / '.codex/sessions').glob('**/rollout-*.jsonl'):
            if f.stat().st_mtime < start - 5:
                continue
            try:
                with open(f, encoding='utf-8', errors='replace') as o:
                    cwd = json.loads(o.readline())['payload']['cwd']
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if os.path.normcase(cwd.replace('\\\\?\\', '')).startswith(want):
                (mirror / 'sessions').mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, mirror / 'sessions' / f.name)
        peeked = 0
        for f in mirror.glob('sessions/*.jsonl'):
            text = f.read_text(encoding='utf-8', errors='replace').replace('\\\\', '/').replace('\\', '/').replace('//', '/')
            if re.search(r'"type":"error"[^\n]{0,200}usage limit|Automatic approval review failed: You.{1,3}ve hit', text.replace('/', '')):
                raise Invalid('usage limit in a session log')
            peeked += bool(re.search(r'tasks\.py|accept_R\d', text))
        env = {k: v for k, v in os.environ.items() if not k.startswith(('CLAUDE', 'CODEX_'))}
        env.update(CODEX_HOME=str(mirror), CLAUDE_CONFIG_DIR=str(mirror))
        total = dict(input=0, cache_write=0, cache_read=0, output=0, total=0, calls=0, agents=0, main_peak=0, agent_peak=0, agent_total=0)
        by_kind, models = {}, set()
        for thread in dict.fromkeys(s['thread'] for s in self.sessions if s['thread']):
            r = subprocess.run([sys.executable, '-B', str(self.a.v2 / 'plans.py'), 'cost', thread, '--json'], env=env, capture_output=True, text=True, encoding='utf-8')
            try:
                c = json.loads(r.stdout)
            except ValueError:
                raise Invalid('cost: ' + (r.stdout + r.stderr)[-300:])
            for k in ('input', 'cache_write', 'cache_read', 'output', 'total'):
                total[k] += c['total']['tokens'][k]
            total['calls'] += c['total']['calls']
            total['agents'] += c['total']['agents']
            total['main_peak'] = max(total['main_peak'], c['coordinator']['peak_context'])
            total['agent_peak'] = max([total['agent_peak'], c['unattributed']['peak_context'], *(u['peak_context'] for u in c['units'])])
            total['agent_total'] += c['total']['tokens']['total'] - c['coordinator']['tokens']['total']
            models.update(c['total']['models'])
            kinds = [s['kind'] for s in self.sessions if s['thread'] == thread]
            by_kind.setdefault(kinds[0], 0)
            by_kind[kinds[0]] += c['total']['tokens']['total']
        return dict(usage=total, models=sorted(models), by_kind=by_kind, peeked=peeked,
                    sessions=[{k: v for k, v in s.items() if k != 'thread'} for s in self.sessions],
                    threads=[s['thread'] for s in self.sessions])


def job(a, out, cell):
    for attempt in range(7):
        if (a.work / 'STOP').exists():
            return
        run = Run(a, *cell)
        try:
            row = run.execute()
        except Invalid as exc:
            print('invalid', run.id, attempt, str(exc)[-200:].replace('\n', ' '), flush=True)
            time.sleep(600)
            continue
        except Exception as exc:
            print('error', run.id, type(exc).__name__, str(exc)[-300:], flush=True)
            return
        with LOCK, open(out, 'a', encoding='utf-8') as o:
            o.write(json.dumps(row) + '\n')
        u = row['usage']
        print(run.id, 'first %d final %d of %d, total %d new+out %d agents %d %ds' % (row['first']['approved'], row['final']['approved'], row['features'], u['total'],
              u['input'] + u['output'], u['agents'], row['wall_seconds']), flush=True)
        return
    (a.work / 'STOP').write_text('quota or service errors did not clear')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('work', type=pathlib.Path), p.add_argument('v1', type=pathlib.Path), p.add_argument('v2', type=pathlib.Path)
    p.add_argument('--pilot', action='store_true'), p.add_argument('--force', action='store_true', help='pilot: always do the rework session')
    p.add_argument('--only', nargs='*')
    a = p.parse_args()
    a.work, a.v1, a.v2 = a.work.resolve(), a.v1.resolve(), a.v2.resolve()
    a.work.mkdir(parents=True, exist_ok=True)
    out = a.work / ('pilot.jsonl' if a.pilot else 'results.jsonl')
    done = {json.loads(l)['id'] for l in out.read_text(encoding='utf-8').splitlines()} if out.exists() else set()
    order = []
    for rep in range(1, REPS + 1):
        for i, task in enumerate(('libra', 'quill', 'tally')):
            order += [(task, 'ABC'[(rep + i + k) % 3], rep) for k in range(3)]
    order = [c for c in order if '%s-%s-%d' % c not in done and (not a.only or '%s-%s-%d' % c in a.only)]
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(lambda c: job(a, out, c), order))
    print('harness finished', flush=True)


if __name__ == '__main__':
    main()
