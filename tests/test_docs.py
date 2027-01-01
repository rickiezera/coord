"""What the README and docs promise matches the script. python -m unittest tests/test_docs.py"""
import pathlib, re, subprocess, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PLANS = ROOT / 'skills' / 'coord' / 'plans.py'
sys.path.insert(0, str(PLANS.parent)); sys.dont_write_bytecode = True
import plans

README = (ROOT / 'README.md').read_text(encoding='utf-8')
DOCS = [ROOT / 'README.md', *sorted((ROOT / 'docs').glob('*.md'))]
COMMAND = re.compile(r'/coord ([a-z]+)')
MONEY = re.compile(r'\b(pric(e|es|ed|ing)|money|dollars?|usd|eur|brl|billing|expensive|cheap(er|est)?)\b|\$\s?\d|R\$|€|£', re.I)
SAVING = re.compile(r'\b(sav(e|es|ed|ing|ings)|fewer|less|reduc\w+|econom\w+)\b', re.I)
PERCENT = re.compile(r'\d\s*(%|percent\b)', re.I)
LINK = re.compile(r'\]\(([^)\s]+)\)')


def slug(heading):
    """The anchor GitHub gives a heading."""
    return re.sub(r'[^\w\- ]', '', heading.lower()).replace(' ', '-')


class Readme(unittest.TestCase):
    def test_commands_are_those_of_help(self):
        self.assertEqual(set(COMMAND.findall(README)), set(COMMAND.findall(plans.HELP)))

    def test_plan_example_passes_check(self):
        examples = [x for x in re.findall(r'(?ms)^```markdown\n(.*?)^```', README) if '## S1' in x]
        self.assertEqual(len(examples), 1)
        for sign in ('check: `', '(approved 2', '- evidence: pass', 'review: yes'):
            self.assertIn(sign, examples[0])
        with tempfile.TemporaryDirectory() as t:
            (pathlib.Path(t) / 'checkout.md').write_text(examples[0], encoding='utf-8')
            r = subprocess.run([sys.executable, '-B', str(PLANS), 'check', 'checkout.md'], cwd=t, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('4 units, 0 errors', r.stdout)


class Docs(unittest.TestCase):
    def test_relative_links_exist(self):
        for doc in DOCS:
            text = doc.read_text(encoding='utf-8')
            anchors = {slug(h) for h in re.findall(r'(?m)^#{1,6} (.+?)\s*$', text)}
            for link in LINK.findall(text):
                if re.match(r'[a-z]+:', link): continue
                path, _, anchor = link.partition('#')
                with self.subTest(doc=doc.name, link=link):
                    if path: self.assertTrue((doc.parent / path).exists())
                    else: self.assertIn(anchor, anchors)

    def test_no_money_words(self):
        for doc in DOCS:
            with self.subTest(doc=doc.name):
                self.assertIsNone(MONEY.search(doc.read_text(encoding='utf-8')))

    def test_no_percentage_next_to_a_savings_claim(self):
        for doc in DOCS:
            for block in re.split(r'\n\s*\n', doc.read_text(encoding='utf-8')):
                with self.subTest(doc=doc.name, block=block[:60]):
                    self.assertFalse(SAVING.search(block) and PERCENT.search(block))


if __name__ == '__main__':
    unittest.main()
