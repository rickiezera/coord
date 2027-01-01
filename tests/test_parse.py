"""The plan parser and the check command."""
import pathlib, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_coord import PLAN, PLANS, Base
import parse, plans

OLD = {
    'todo': '# Coisas\n\n## Fase 1: Início\n- [x] criar o botão\n- [ ] ação: testar `x|y`\n  1. [ ] sub item\n\n## Fase 2\n* [!] parado | motivo: chuva\nPare aqui e mostre\n```\n- [ ] exemplo\n```\n',
    'table_plan': '# Table\n\n| [x] U1 | build |\n| [ ] U1 | test |\n| U2 [~] | ship |\n\n| U3 | [ ] | other |\n',
    'phases_plan': '# Roadmap\n\n## Phase 1\nDo this.\n\n## Phase 2\nDo that (approved yesterday).\n**Stop: look (approved soon)**\n\n## Próximo passo\n\nligar a fase 2\n',
}
LISTED = {
    'todo': '1 done, 0 started, 1 blocked, 3 open\n\nFase 1: Início\n  [x] criar o botão\n  [ ] ação: testar `x|y`\n  [ ] sub item\n\nFase 2\n  [!] parado\n  -- Pare aqui e mostre\n  [ ] exemplo\n',
    'table_plan': '1 done, 1 started, 0 blocked, 1 open\n\nTable\n  [x] U1\n  [ ] U1\n  [~] U2\n',
    'phases_plan': '0 done, 0 started, 0 blocked, 0 open\n\nPhase 2\n  -- Stop: look (approved soon)\n\nnext: ligar a fase 2\n',
}


def units(*lines): return parse.parse('# p\n## S1: a\n' + '\n'.join('- ' + l for l in lines) + '\n**Stop: see**\n')
def found(*lines): return [(n, kind, x) for n, kind, x in parse.problems(units(*lines))]
def full(i, after='none', files=None, state=' ', extra=''): return f'[{state}] {i} Goal | files: {files or i + ".py"} | after: {after} | check: true{extra}'


class Parse(unittest.TestCase):
    def test_shape(self):
        p = parse.parse(PLAN); self.assertEqual(p.title, 'checkout')
        self.assertEqual([(s.n, s.line, s.title, [u.id for u in s.units], s.stop, s.stop_line) for s in p.sessions],
                         [(1, 2, 'S1: Payment', ['U1', 'U2'], 'try a purchase', 5), (2, 6, 'S2: Email', ['U3', 'U4'], None, 0)])
        u = p.units[2]; self.assertEqual((u.line, u.id, u.state, u.title, u.files, u.uses, u.after, u.check, u.session), (7, 'U3', ' ', 'Send the receipt', ['mail/'], None, ['U2'], 'pytest', 2))
        u = p.units[3]; self.assertEqual((u.state, u.title, u.files, u.after, u.check), ('!', 'Blocked thing', None, None, None))

    def test_unit_line(self):
        u = units('[~] **U1** (base 0d76132, 2027-01-01 01:24:08) Ação: `a|b` | files: `src/é.py` (new), {a,b}.ts | uses: port 3000, build | owner: Ana | check: make | tail -1 | after: none (free)').units[0]
        self.assertEqual((u.base, u.time, u.title), ('0d76132', '2027-01-01 01:24:08', 'Ação: `a|b`'))
        self.assertEqual((u.files, u.uses, u.after, u.extra, u.check), (['src/é.py', '{a,b}.ts'], ['port 3000', 'build'], [], {'owner': 'Ana'}, 'make | tail -1'))
        for l, title in (('[ ] U1: do', 'do'), ('[ ] **U1 do** it', 'do it'), ('U1 [X] do', 'do'), ('[ ] U1 - do', 'do')):
            u = units(l).units[0]; self.assertEqual((u.id, u.title), ('U1', title), l)

    def test_below(self):
        p = parse.parse('- [x] U1 a\n  - done: ok\n\n    more\n  - [ ] sub\n- [ ] U2 b\ntext\n  not below\n')
        self.assertEqual([u.below for u in p.units], [[(2, '  - done: ok'), (4, '    more'), (5, '  - [ ] sub')], []])

    def test_units_of_other_plans_are_not_ours(self):
        for text, ids, unread in (('U4, `race_vfx` U5 and U7, `race_sfx` U5', ['U4'], '`race_vfx` U5 and U7, `race_sfx` U5'), ('S1 approved, `kart` U8 in `main`', [], 'S1 approved, `kart` U8 in `main`'),
                                  ('U3 of `other`, U2', ['U2'], 'U3 of `other`'), ('`U1`, `U2`', ['U1', 'U2'], ''), ('U4 in `main`', ['U4'], None)):
            got = parse.dependencies(text); self.assertEqual(got[0], ids, text)
            if unread is not None: self.assertEqual(got[1].strip(' `,'), unread.strip(' `,'), text)

    def test_id_in_parentheses_is_a_mention(self):
        self.assertEqual(parse.uid('(U7) Bell follows'), ''); self.assertEqual(parse.uid('**U7** Bell'), 'U7'); self.assertEqual([u.id for u in parse.parse('# p\n- [x] U7 a\n- [x] (U7) b\n').units], ['U7'])

    def test_after(self):
        for text, want in (('none', []), ('U1', ['U1']), ('u1, U2', ['U1', 'U2']), ('U2-U4', ['U2', 'U3', 'U4']), ('U2–4', ['U2', 'U3', 'U4']), ('U4-U3, U3', ['U3', 'U4']),
                           ('U1 (the (real) API, not U9), U2 (x)', ['U1', 'U2']), ('U1 and U3', ['U1', 'U3']), ('-', []), ('none (U7 later)', [])):
            self.assertEqual(parse.dependencies(text), (want, ''), text)
        self.assertEqual(parse.dependencies('U1, S2'), (['U1'], 'S2')); self.assertEqual(parse.dependencies('U1-U999999999')[0], [])

    def test_bom_crlf_and_lines(self):
        for s in (PLAN, PLAN.replace('\n', '\r\n'), PLAN.replace('\n', '\r'), '\ufeff' + PLAN.replace('\n', '\r\n')):
            self.assertEqual(parse.parse(s), parse.parse(PLAN)); self.assertEqual(parse.parse(parse.decode(s.encode())), parse.parse(PLAN))

    def test_code_blocks(self):
        p = parse.parse('# p\n## S1\n```md\n- [ ] U1 example\n## S9\n```\n- [ ] U1 real\n~~~\n```\n- [ ] U2 example\n~~~\n- [ ] U3 `x`\n')
        self.assertEqual([(u.id, u.line) for u in p.units], [('U1', 7), ('U3', 12)]); self.assertEqual(len(p.sessions), 1)
        p = parse.parse('- [ ] U1 a\n```\n- [ ] U2 b\n'); self.assertEqual((len(p.units), p.open_fence), (2, 2))  # never hides real units

    def test_sessions(self):
        names = lambda s: [(x.title, len(x.units)) for x in parse.parse(s).sessions]
        self.assertEqual(names('# p\n- [ ] U1 a\n'), [('p', 1)]); self.assertEqual(names('- [ ] U1 a\n'), [('', 1)])
        self.assertEqual(names('# p\n## Context\ntext\n## Fase 1\n### Detail\n- [ ] U1 a\n### More\n- [ ] U2 a\n## Decisions\n- Stop: no\n## Log\n'), [('Fase 1', 2)])
        self.assertEqual(names('# p\n## Plan\n### Backend\n- [ ] U1 a\n### Site\n- [ ] U2 a\n'), [('Backend', 1), ('Site', 1)])
        self.assertEqual(names('# S1\n- [ ] U1 a\n# S2\n- [ ] U2 a\n'), [('S1', 1), ('S2', 1)])

    def test_approval(self):
        def stop(l): s = parse.parse(f'## S1\n- [ ] U1 a\n{l}\n').sessions[0]; return s.stop, s.approved, bool(s.approval_error)
        for l, want in (('**Stop: look**', ('look', None, False)), ('**Stop: look (approved 2026-01-31)**', ('look', '2026-01-31', False)), ('**Pare: veja** (approved 2026-01-31)', ('veja', '2026-01-31', False)),
                        ('- Parar: veja', ('veja', None, False)), ('**Stop**', ('', None, False)), ('Stop: read (approved items only)', ('read (approved items only)', None, False)), ('Stop words are ignored', (None, None, False))):
            self.assertEqual(stop(l), want, l)
        for x in ('(approved)', '(approved 2026-02-30)', '(approved 31/01/2026)', '(approved 2026-1-3)', '(approved by Ana)', '(approved yesterday)', '(approved 2026-01-31) but wait', '(approved 2026-01-31'):
            self.assertEqual(stop(f'Stop: look {x}')[1:], (None, True), x)


class Problems(unittest.TestCase):
    def errors(self, *lines): return [(n, x) for n, kind, x in found(*lines) if kind == 'error']
    def warnings(self, *lines): self.assertEqual(self.errors(*lines), []); return [x for _, _, x in found(*lines)]

    def test_clean(self):
        self.assertEqual(found(full('U1', state='x'), full('U2', 'U1'), full('U3', 'u1-u2')), [])

    def test_repeated_and_missing(self):
        self.assertEqual(self.errors(full('U1'), full('u1')), [(4, 'U1 is repeated, first in line 3')])
        self.assertEqual(self.errors(full('U1', 'U7')), [(3, 'U1 depends on U7, which does not exist')])
        self.assertEqual(self.errors(full('U1', 'U1')), [(3, 'U1 depends on itself')])

    def test_cycles(self):
        e = self.errors(full('U1', 'U3'), full('U2', 'U1'), full('U3', 'U2'), full('U4', 'U3'), full('U5', 'U6'), full('U6', 'U5'))
        self.assertEqual(e, [(3, 'cycle, each waits for the next: U1 -> U3 -> U2 -> U1'), (7, 'cycle, each waits for the next: U5 -> U6 -> U5')])
        self.assertEqual(self.errors(*[full(f'U{i}', f'U{i - 1}' if i > 1 else 'none') for i in range(1, 1500)]), [])  # a long chain is no problem

    def test_invalid_state(self):
        for l in ('[y] U1 a', '[] U1 a', '[  ] U1 a', '[done] U1 a | files: x', 'U1 [y] a | files: x'): self.assertIn('U1 has an invalid state', self.errors(l)[0][1], l)
        for l in ('[1](U1.md) a', '[note] U1 was hard', '[2026-01-01] U1 closed', 'U1 [link](x) a', '[ ] U1.1 a', '[ ] U1-U3 a'): self.assertEqual(units(l).units, [], l)

    def test_bad_approval(self):
        p = parse.parse('## S1\n- ' + full('U1') + '\n**Stop: x (approved 2026-13-01)**\n'); e = parse.problems(p)
        self.assertEqual([(n, k) for n, k, _ in e], [(3, 'error')]); self.assertIn('(approved YYYY-MM-DD)', e[0][2])

    def test_warnings(self):
        self.assertEqual(self.warnings('[ ] U1 a', '[ ] U2 b', '[ ] U3 c | files: none | after: none'), ['no files, after, check in U1, U2', 'no check in U3'])
        self.assertEqual(self.warnings(full('U1'), full('U2', 'U1', state='x')), ['U2 is [x] but depends on U1, which is [ ]'])
        self.assertEqual(self.warnings(full('U1', state='~')), ['U1 is [~] without "(base <commit>, <date time>)"'])
        self.assertEqual(self.warnings(full('U1', 'S4')), ['U1: "after" has text that is not a unit: S4'])
        w = parse.problems(parse.parse('## S1: a\n- ' + full('U1'))); self.assertEqual(w, [(1, 'warning', 'no Stop line in session 1 "S1: a"')])

    def test_cannot_run_together(self):
        say = 'cannot run at the same time: '
        self.assertEqual(self.warnings(full('U1', files='src/'), full('U2', files='SRC/a.py'), full('U3', 'U2', files='src/a.py'), full('U4', state='x', files='src/')), [say + 'U1 with U2, U3 (share src/a.py)'])
        self.assertEqual(self.warnings(full('U1', extra=' | uses: Port 3000'), full('U2', extra=' | uses: port-3000')), [say + 'U1, U2 (share uses Port 3000)'])
        self.assertEqual(self.warnings(full('U1', files='a'), full('U2', 'U1'), full('U3', 'U2', files='a')), [])
        w = self.warnings(*[full(f'U{i}', files='a, b') for i in range(1, 21)]); self.assertEqual(len(w), 1); self.assertIn('U20 (share a, b)', w[0])
        self.assertLess(len(self.warnings(*[full(f'U{i}', files=', '.join(f'f{i * j}' for j in range(1, 12))) for i in range(1, 21)])), 12)

    def test_other_formats(self):
        for name, s in {**OLD, 'empty': '', 'prose': 'Stop: (approved)\n\n1. one\n'}.items():
            p = parse.problems(parse.parse(s)); self.assertEqual([k for _, k, _ in p], ['warning'], name)


class Commands(Base):
    def setUp(self): super().setUp(); self.dir = self.home / 'plans'; self.dir.mkdir()

    def test_old_plans_list_as_before(self):
        for name, s in OLD.items():
            for raw in (s.encode(), ('\ufeff' + s.replace('\n', '\r\n')).encode()):
                f = self.dir / f'{name}.md'; f.write_bytes(raw); self.assertEqual(self.py(PLANS, 'list', name), f'./plans/{name}.md\n{LISTED[name]}', name)
        self.assertIn('0 errors, 1 warning', self.py(PLANS, 'check', 'todo'))

    def test_check(self):
        f = self.dir / 'ação.md'; raw = ('\ufeff## S1: é\r\n- ' + full('U1', 'U2') + '\r\n- ' + full('U2', 'U1') + '\r\n').encode(); f.write_bytes(raw)
        for want in ('ação', 'plans/ação.md'):
            self.assertEqual(self.py(PLANS, 'check', want, code=1), f'{f.as_posix()}\nline 2: error: cycle, each waits for the next: U1 -> U2 -> U1\nline 1: warning: no Stop line in session 1 "S1: é"\n2 units, 1 error, 1 warning\n')
        self.assertEqual(f.read_bytes(), raw); self.assertEqual([x.name for x in self.dir.iterdir()], ['ação.md'])
        f.write_text('## S1\n- ' + full('U1') + '\nStop: x\n', encoding='utf-8'); self.assertIn('\n1 unit, 0 errors, 0 warnings\n', self.py(PLANS, 'check', 'ação'))
        self.py(PLANS, 'check', 'zzz', code=2); self.py(PLANS, 'check', code=2)

    def test_names_kept(self):
        for n in ('overlap', 'price', 'boxes', 'field', 'paths', 'uid'): self.assertTrue(callable(getattr(plans, n)), n)


if __name__ == '__main__':
    unittest.main()
