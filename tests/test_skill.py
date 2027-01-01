"""SKILL.md against the scripts it drives: commands, help, example plan, brief tag and size."""
import argparse, pathlib, re, sys, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SKILL = ROOT / 'skills' / 'coord'
sys.path.insert(0, str(SKILL))
import doctor, evidence, logs, parse, plans, usage

TEXT = (SKILL / 'SKILL.md').read_text(encoding='utf-8')
LIMIT = 11_221  # bytes of SKILL.md in 0ba865f, before the scripts took over part of its rules


def scripts():
    sub = argparse.ArgumentParser().add_subparsers()
    for m in (plans, doctor, evidence, logs, usage): m.commands(sub)
    return set(sub.choices)


def table():
    """The user commands: the first word of each code span in the first column."""
    rows = re.findall(r'^\| (`.*?) \| ', TEXT.replace(r'\|', '/'), re.M)
    return {m for r in rows for m in re.findall(r'`([a-z]+)', r)}


class Skill(unittest.TestCase):
    def test_frontmatter(self):
        head = TEXT.split('---\n')[1]; keys = dict(re.findall(r'^([\w-]+): (.+)$', head, re.M))
        self.assertEqual({'name', 'description', 'argument-hint', 'disable-model-invocation'}, set(keys))
        self.assertEqual(('coord', 'true'), (keys['name'], keys['disable-model-invocation'])); self.assertIn('$ARGUMENTS', TEXT)
        for c in table(): self.assertIn(c, keys['argument-hint'])

    def test_every_script_command_named_exists(self):
        named = set(re.findall(r'`P ([a-z]+)', TEXT)); self.assertLessEqual({'ready', 'claim', 'check', 'verify', 'evidence', 'run', 'logs', 'cost'}, named)
        self.assertLessEqual(named, scripts())

    def test_table_and_help_list_the_same_commands(self):
        self.assertEqual(table(), set(re.findall(r'^/coord ([a-z]+)', plans.HELP, re.M)))

    def test_help_is_aligned(self):
        rows = [l for l in plans.HELP.splitlines() if l.startswith('/coord')]
        for l in rows: self.assertRegex(l, r'^.{30} \S')

    def test_size_and_words(self):
        self.assertLess(len(TEXT.encode('utf-8')), LIMIT)
        for s in (TEXT.replace('never money', ''), plans.HELP): self.assertNotRegex(s, r'(?i)US\$|\bUSD\b|dollar|price|money')

    def test_example_plan_passes_check(self):
        plan = parse.parse(re.search(r'^```\n(.*?)^```', TEXT, re.M | re.S)[1])
        self.assertEqual(['U1', 'U2'], [u.id for u in plan.units]); self.assertEqual([], parse.problems(plan))
        for u in plan.units: self.assertTrue(evidence.command_of(u.check), u.id)

    def test_brief_tag_is_what_cost_reads(self):
        tag = re.search(r'`(coord: <plan> U3)`', TEXT)[1].replace('<plan>', 'shop_checkout'); self.assertIn('` try 2`', TEXT); self.assertIn('` fix`', TEXT)
        for end in ('', ' try 2', ' fix', ' try 2 fix'): self.assertTrue(usage.tag(tag + end + '\nGoal'), end)

    def test_task_names_are_what_cost_reads(self):
        names = re.findall(r'`(u3(?:_try2|_fix)?_<plan>)`', TEXT); self.assertEqual(3, len(names), names)
        got = [usage.TASK.fullmatch(n.replace('<plan>', 'shop_checkout')) for n in names]
        self.assertEqual([('3', None, None, 'shop_checkout'), ('3', '2', None, 'shop_checkout'), ('3', None, '_fix', 'shop_checkout')], [m and m.groups() for m in got])

    def test_approval_format_is_what_ready_reads(self):
        self.assertIn('(approved YYYY-MM-DD)', TEXT); stop = '- [ ] U1 x\n**Stop: look (approved 2027-01-01)**'
        self.assertEqual('2027-01-01', parse.parse(stop).sessions[0].approved)


if __name__ == '__main__':
    unittest.main()
