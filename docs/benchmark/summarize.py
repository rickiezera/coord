"""results.jsonl -> runs.csv (no session ids or paths), and the tables of docs/benchmark.md from that CSV.

python summarize.py --csv results.jsonl runs.csv
python summarize.py runs.csv
"""
import csv, json, statistics, sys

NAMES = {'A': 'A plain chat', 'B': 'B coord v1.1.0', 'C': 'C coord v1.2.0'}
COLUMNS = ('task condition rep features approved_first approved_final suite_passes plan_written total_tokens new_input cache_read cache_write output '
           'main_peak agent_peak agents calls agent_tokens plan_tokens run_tokens work_tokens rework_tokens rework_round timeouts failed_sessions wall_seconds models').split()


def to_csv(src, dst):
    rows = [json.loads(l) for l in open(src, encoding='utf-8')]
    order = ('libra', 'quill', 'tally')
    with open(dst, 'w', newline='', encoding='utf-8') as out:
        w = csv.writer(out, lineterminator='\n')
        w.writerow(COLUMNS)
        for r in sorted(rows, key=lambda r: (order.index(r['task']), r['condition'], r['rep'])):
            u, k = r['usage'], r['by_kind']
            w.writerow([r['task'], r['condition'], r['rep'], r['features'], r['first']['approved'], r['final']['approved'], int(r['final']['suite']),
                        '' if r['plan'] is None else int(r['plan']), u['total'], u['input'], u['cache_read'], u['cache_write'], u['output'], u['main_peak'], u['agent_peak'],
                        u['agents'], u['calls'], u['agent_total'], k.get('plan', 0), k.get('run', 0), k.get('work', 0), k.get('rework', 0),
                        int(any(s['kind'] == 'rework' for s in r['sessions'])), sum(s['timeout'] for s in r['sessions']),
                        sum(not s['completed'] and not s['timeout'] for s in r['sessions']), r['wall_seconds'], ' '.join(r['models'])])


def k(n):
    return '%.2fM' % (n / 1e6) if n >= 999500 else '%.0fk' % (n / 1e3)


def spread(values, show=k):
    return '%s (%s-%s)' % (show(statistics.median(values)), show(min(values)), show(max(values))) if values else '-'


def tables(path):
    rows = list(csv.DictReader(open(path, encoding='utf-8')))
    for r in rows:
        for c in COLUMNS[2:-1]:
            r[c] = int(r[c] or 0)
        r['new_out'] = r['new_input'] + r['output']
    print('| Task | Condition | Runs | Approved, first | Approved, after rework | Tokens per approved feature | New input + output per approved feature | Total tokens | Time, min |')
    print('|---|---|---|---|---|---|---|---|---|')
    cells = {}
    for r in rows:
        cells.setdefault((r['task'], r['condition']), []).append(r)
    for (task, cond), rs in cells.items():
        n = rs[0]['features']
        per = lambda c: [r[c] / r['approved_final'] for r in rs if r['approved_final']]
        none = sum(not r['approved_final'] for r in rs)
        note = ' (%d run with none approved)' % none if none else ''
        print('| %s | %s | %d | %s of %d | %s of %d | %s%s | %s | %s | %s |' % (
            task, NAMES[cond], len(rs), ', '.join(str(r['approved_first']) for r in rs), n, ', '.join(str(r['approved_final']) for r in rs), n,
            spread(per('total_tokens')), note, spread(per('new_out')), spread([r['total_tokens'] for r in rs]),
            spread([r['wall_seconds'] / 60 for r in rs], lambda v: '%.0f' % v)))
    print('\n| Task | Condition | New input | Cache read | Output | Peak, main | Peak, agents | Agents | Calls | Planning share | Runs with rework |')
    print('|---|---|---|---|---|---|---|---|---|---|---|')
    for (task, cond), rs in cells.items():
        med = lambda c, show=k: show(statistics.median(r[c] for r in rs))
        share = statistics.median(r['plan_tokens'] / r['total_tokens'] for r in rs)
        print('| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %d of %d |' % (task, NAMES[cond], med('new_input'), med('cache_read'), med('output'), med('main_peak'),
              med('agent_peak') if med('agents', int) else '-', med('agents', lambda v: '%g' % v), med('calls', lambda v: '%g' % v),
              '-' if cond == 'A' else '%.2f' % share, sum(r['rework_round'] for r in rs), len(rs)))
    print('\nPooled total tokens per approved feature (all runs of the cell summed), and against A:')
    for task in dict.fromkeys(t for t, _ in cells):
        pooled = {c: sum(r['total_tokens'] for r in rs) / max(sum(r['approved_final'] for r in rs), 1) for (t, c), rs in cells.items() if t == task}
        new = {c: sum(r['new_out'] for r in rs) / max(sum(r['approved_final'] for r in rs), 1) for (t, c), rs in cells.items() if t == task}
        print(task, ', '.join('%s %s' % (c, k(v)) + (' (%.1fx A)' % (v / pooled['A']) if c != 'A' and 'A' in pooled else '') for c, v in sorted(pooled.items())),
              '| new+out:', ', '.join('%s %s' % (c, k(v)) + (' (%.1fx A)' % (v / new['A']) if c != 'A' and 'A' in new else '') for c, v in sorted(new.items())))
    print('\nModels:', sorted({(r['condition'], r['models']) for r in rows}))
    print('timeouts', sum(r['timeouts'] for r in rows), 'failed sessions', sum(r['failed_sessions'] for r in rows), 'suite broken', sum(not r['suite_passes'] for r in rows))


if __name__ == '__main__':
    if sys.argv[1] == '--csv':
        to_csv(*sys.argv[2:4])
    else:
        tables(sys.argv[1])
