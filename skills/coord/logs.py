"""The run command: the full output stays in a temp file, only the signal comes back."""
import collections, os, pathlib, re, subprocess, sys, tempfile, time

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


def commands(sub):
    c = sub.add_parser('run'); c.add_argument('what', nargs='?', default=''); c.add_argument('--tail', type=int, default=5); c.set_defaults(go=lambda a: run(a.what, a.tail))
