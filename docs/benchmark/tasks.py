"""Deterministic task generator: code bases, requests, hidden acceptance tests and reference solutions.

python tasks.py        check every task: base suite passes, hidden tests fail on the base and pass on the reference
"""
import pathlib, shutil, subprocess, sys, tempfile, textwrap

NOISE = '''
import logging, sys
logging.basicConfig(stream=sys.stderr, level=logging.DEBUG, format="%(levelname)s %(name)s %(funcName)s: %(message)s")
'''


def d(s):
    return textwrap.dedent(s).lstrip('\n')


# ---------------------------------------------------------------- libra: features on a layered application
LIBRA = {
    'libra/__init__.py': '',
    'libra/log.py': 'import logging\n\nlog = logging.getLogger("libra")\n',
    'libra/errors.py': d('''
        class LibraError(Exception):
            """Base error of the application."""


        class NotFound(LibraError):
            pass


        class LoanError(LibraError):
            pass
        '''),
    'libra/policy.py': d('''
        """Lending rules in one place."""
        LOAN_DAYS = 14
        MAX_LOANS = 5
        '''),
    'libra/models.py': d('''
        import datetime
        from dataclasses import dataclass, field


        @dataclass
        class Book:
            isbn: str
            title: str
            author: str
            copies: int = 1
            tags: list = field(default_factory=list)


        @dataclass
        class Member:
            id: int
            name: str
            email: str
            active: bool = True


        @dataclass
        class Loan:
            id: int
            isbn: str
            member_id: int
            start: datetime.date
            due: datetime.date
            returned: datetime.date = None
        '''),
    'libra/validate.py': d('''
        from .errors import LibraError


        def isbn(value):
            digits = value.replace("-", "")
            if not digits.isdigit() or len(digits) not in (10, 13):
                raise LibraError("invalid isbn: %s" % value)
            return value


        def email(value):
            name, _, host = value.partition("@")
            if not name or "." not in host:
                raise LibraError("invalid email: %s" % value)
            return value.lower()


        def positive(value, what):
            if value < 1:
                raise LibraError("%s must be at least 1" % what)
            return value
        '''),
    'libra/catalog.py': d('''
        from . import validate
        from .errors import NotFound, LibraError
        from .log import log
        from .models import Book


        class Catalog:
            def __init__(self):
                self.books = {}

            def add(self, isbn, title, author, copies=1, tags=()):
                validate.isbn(isbn)
                validate.positive(copies, "copies")
                if isbn in self.books:
                    raise LibraError("isbn already in the catalog: %s" % isbn)
                book = self.books[isbn] = Book(isbn, title, author, copies, list(tags))
                log.debug("added %s %r copies=%d", isbn, title, copies)
                return book

            def get(self, isbn):
                try:
                    return self.books[isbn]
                except KeyError:
                    raise NotFound("no book %s" % isbn) from None

            def remove(self, isbn):
                self.get(isbn)
                del self.books[isbn]
                log.debug("removed %s", isbn)

            def all(self):
                return list(self.books.values())

            def search(self, query):
                found = [b for b in self.books.values() if query in b.title]
                log.debug("search %r: %d found", query, len(found))
                return found
        '''),
    'libra/members.py': d('''
        from . import validate
        from .errors import NotFound, LibraError
        from .log import log
        from .models import Member


        class Members:
            def __init__(self):
                self.members = {}

            def register(self, name, email):
                email = validate.email(email)
                if any(m.email == email for m in self.members.values()):
                    raise LibraError("email already registered: %s" % email)
                member = Member(len(self.members) + 1, name, email)
                self.members[member.id] = member
                log.debug("registered member %d %s", member.id, name)
                return member

            def get(self, member_id):
                try:
                    return self.members[member_id]
                except KeyError:
                    raise NotFound("no member %s" % member_id) from None

            def all(self):
                return list(self.members.values())
        '''),
    'libra/loans.py': d('''
        import datetime

        from . import policy
        from .errors import LoanError, NotFound
        from .log import log
        from .models import Loan


        class Loans:
            def __init__(self, catalog, members):
                self.catalog = catalog
                self.members = members
                self.loans = {}

            def active(self):
                return [l for l in self.loans.values() if l.returned is None]

            def get(self, loan_id):
                try:
                    return self.loans[loan_id]
                except KeyError:
                    raise NotFound("no loan %s" % loan_id) from None

            def available(self, isbn):
                book = self.catalog.get(isbn)
                return book.copies - sum(l.isbn == isbn for l in self.active())

            def borrow(self, isbn, member_id, today):
                member = self.members.get(member_id)
                if not member.active:
                    raise LoanError("member %d is not active" % member_id)
                if self.available(isbn) < 1:
                    raise LoanError("no copy of %s available" % isbn)
                if sum(l.member_id == member_id for l in self.active()) >= policy.MAX_LOANS:
                    raise LoanError("member %d has too many loans" % member_id)
                loan = Loan(len(self.loans) + 1, isbn, member_id, today, today + datetime.timedelta(days=policy.LOAN_DAYS))
                self.loans[loan.id] = loan
                log.debug("loan %d: %s to %d due %s", loan.id, isbn, member_id, loan.due)
                return loan

            def return_(self, loan_id, today):
                loan = self.get(loan_id)
                if loan.returned is not None:
                    raise LoanError("loan %d already returned" % loan_id)
                loan.returned = today
                log.debug("loan %d returned %s", loan_id, today)
                return loan
        '''),
    'libra/library.py': d('''
        from .catalog import Catalog
        from .loans import Loans
        from .members import Members


        class Library:
            def __init__(self):
                self.catalog = Catalog()
                self.members = Members()
                self.loans = Loans(self.catalog, self.members)
        '''),
    'libra/storage.py': d('''
        import datetime
        import json

        from .library import Library
        from .log import log
        from .models import Book, Member, Loan


        def _date(value):
            return datetime.date.fromisoformat(value) if value else None


        def dump(lib):
            return {
                "books": [vars(b) for b in lib.catalog.all()],
                "members": [vars(m) for m in lib.members.all()],
                "loans": [{"id": l.id, "isbn": l.isbn, "member_id": l.member_id, "start": l.start.isoformat(),
                           "due": l.due.isoformat(), "returned": l.returned.isoformat() if l.returned else None}
                          for l in lib.loans.loans.values()],
            }


        def save(lib, path):
            with open(path, "w", encoding="utf-8") as out:
                json.dump(dump(lib), out, indent=1)
            log.debug("saved %s", path)


        def load(path):
            with open(path, encoding="utf-8") as src:
                data = json.load(src)
            lib = Library()
            for b in data["books"]:
                lib.catalog.books[b["isbn"]] = Book(**b)
            for m in data["members"]:
                lib.members.members[m["id"]] = Member(**m)
            for l in data["loans"]:
                lib.loans.loans[l["id"]] = Loan(l["id"], l["isbn"], l["member_id"], _date(l["start"]), _date(l["due"]), _date(l["returned"]))
            log.debug("loaded %s: %d books", path, len(lib.catalog.books))
            return lib
        '''),
    'libra/reports.py': d('''
        """Text reports."""
        import collections


        def inventory(lib):
            lines = []
            for book in sorted(lib.catalog.all(), key=lambda b: b.title):
                lines.append("%s | %s | %d/%d" % (book.isbn, book.title, lib.loans.available(book.isbn), book.copies))
            return "\\n".join(lines)


        def popular(lib, n=3):
            counts = collections.Counter(l.isbn for l in lib.loans.loans.values())
            return [(lib.catalog.get(isbn).title, k) for isbn, k in counts.most_common(n)]
        '''),
    'libra/cli.py': d('''
        import argparse
        import datetime
        import os
        import sys

        from . import reports, storage
        from .errors import LibraError
        from .library import Library


        def parser():
            p = argparse.ArgumentParser(prog="libra")
            p.add_argument("--db", default="libra.json")
            p.add_argument("--today", type=datetime.date.fromisoformat, default=datetime.date.today())
            sub = p.add_subparsers(dest="command", required=True)
            c = sub.add_parser("add-book")
            c.add_argument("isbn"), c.add_argument("title"), c.add_argument("author"), c.add_argument("--copies", type=int, default=1)
            c = sub.add_parser("add-member")
            c.add_argument("name"), c.add_argument("email")
            c = sub.add_parser("borrow")
            c.add_argument("isbn"), c.add_argument("member", type=int)
            c = sub.add_parser("return")
            c.add_argument("loan", type=int)
            c = sub.add_parser("search")
            c.add_argument("query")
            sub.add_parser("report")
            return p


        def run(lib, args):
            if args.command == "add-book":
                lib.catalog.add(args.isbn, args.title, args.author, args.copies)
            elif args.command == "add-member":
                print(lib.members.register(args.name, args.email).id)
            elif args.command == "borrow":
                print(lib.loans.borrow(args.isbn, args.member, args.today).id)
            elif args.command == "return":
                lib.loans.return_(args.loan, args.today)
            elif args.command == "search":
                for book in lib.catalog.search(args.query):
                    print("%s | %s" % (book.isbn, book.title))
            elif args.command == "report":
                print(reports.inventory(lib))


        def main(argv=None):
            args = parser().parse_args(argv)
            lib = storage.load(args.db) if os.path.exists(args.db) else Library()
            try:
                run(lib, args)
            except LibraError as exc:
                print("error: %s" % exc, file=sys.stderr)
                return 1
            storage.save(lib, args.db)
            return 0


        if __name__ == "__main__":
            sys.exit(main())
        '''),
    'tests/__init__.py': NOISE,
    'tests/test_core.py': d('''
        import datetime, os, tempfile, unittest

        from libra import cli, reports, storage
        from libra.errors import LoanError, LibraError
        from libra.library import Library

        DAY = datetime.date(2030, 3, 1)


        def sample():
            lib = Library()
            lib.catalog.add("9780000000001", "The Sea", "Ana Roy", 2, ["novel"])
            lib.catalog.add("9780000000002", "Sea Birds", "Bo Lin", 1, ["nature"])
            lib.members.register("Carla", "carla@example.org")
            lib.members.register("Davi", "davi@example.org")
            return lib


        class Core(unittest.TestCase):
            def test_borrow_and_return(self):
                lib = sample()
                loan = lib.loans.borrow("9780000000002", 1, DAY)
                self.assertEqual(loan.due, DAY + datetime.timedelta(14))
                with self.assertRaises(LoanError):
                    lib.loans.borrow("9780000000002", 2, DAY)
                lib.loans.return_(loan.id, DAY)
                self.assertEqual(lib.loans.available("9780000000002"), 1)

            def test_search_and_report(self):
                lib = sample()
                self.assertEqual({b.title for b in lib.catalog.search("Sea")}, {"The Sea", "Sea Birds"})
                self.assertIn("Sea Birds | 1/1", reports.inventory(lib))

            def test_duplicates(self):
                lib = sample()
                with self.assertRaises(LibraError):
                    lib.members.register("X", "CARLA@example.org")

            def test_storage(self):
                lib = sample()
                lib.loans.borrow("9780000000001", 1, DAY)
                with tempfile.TemporaryDirectory() as t:
                    storage.save(lib, os.path.join(t, "db.json"))
                    again = storage.load(os.path.join(t, "db.json"))
                self.assertEqual(storage.dump(again)["loans"], storage.dump(lib)["loans"])

            def test_cli(self):
                with tempfile.TemporaryDirectory() as t:
                    db = os.path.join(t, "db.json")
                    self.assertEqual(cli.main(["--db", db, "add-book", "9780000000003", "Dune", "Herbert"]), 0)
                    self.assertEqual(cli.main(["--db", db, "borrow", "9780000000003", "9"]), 1)
        '''),
    'tests/test_bulk.py': d('''
        import datetime, unittest

        from libra.library import Library


        class Bulk(unittest.TestCase):
            def test_many_loans(self):
                lib = Library()
                for i in range(200):
                    lib.catalog.add("978%010d" % i, "Volume %02d" % i, "Author %d" % (i % 7), 1 + i % 3)
                    lib.members.register("Reader %02d" % i, "r%d@example.org" % i)
                day = datetime.date(2030, 1, 1)
                for i in range(400):
                    loan = lib.loans.borrow("978%010d" % (i % 200), 1 + i % 200, day)
                    if i % 2:
                        lib.loans.return_(loan.id, day)
                    elif lib.loans.available(loan.isbn) == 0:
                        lib.loans.return_(loan.id, day)
                self.assertGreater(len(lib.loans.active()), 10)
        '''),
    'README.md': '# libra\n\nA small lending library: `python -m libra.cli --help`. Tests: `python -m unittest discover -s tests -t .`\n',
}

H_LIBRA = d('''
    import contextlib, csv, datetime, io, json, os, tempfile, unittest
    from libra import cli, reports, storage
    from libra.errors import LoanError, LibraError
    from libra.library import Library

    DAY = datetime.date(2030, 3, 1)
    A, B, C = "9780000000011", "9780000000012", "9780000000013"


    def days(n):
        return DAY + datetime.timedelta(n)


    def sample():
        lib = Library()
        lib.catalog.add(A, "Zebra Crossing", "Jos\\u00e9 Lima", 1, ["urban"])
        lib.catalog.add(B, "Ant Hills", "Mara Quin", 1, ["nature", "insects"])
        lib.catalog.add(C, "Bee, \\"Queen\\"", "Mara Quin", 7, ["nature"])
        for name in ("Zoe", "Abel", "Mia"):
            lib.members.register(name, name + "@example.org")
        return lib
    ''')

LIBRA_FEATURES = [
    ('R1', 'search by several words',
     '`Catalog.search(query)` splits the query on whitespace; a book matches when every word appears in its title, author or any of its tags, ignoring case and accents. Results are sorted by title, then isbn. An empty query returns all books, sorted the same way.',
     '''
     class T(unittest.TestCase):
         def test(self):
             c = sample().catalog
             self.assertEqual([b.isbn for b in c.search("JOSE zebra")], [A])
             self.assertEqual([b.isbn for b in c.search("quin NATURE")], [B, C])
             self.assertEqual([b.isbn for b in c.search("insect")], [B])
             self.assertEqual(c.search("quin zebra"), [])
             self.assertEqual([b.isbn for b in c.search("")], [B, C, A])
     '''),
    ('R2', 'loan renewal',
     '`Library.loans.renew(loan_id, today)` moves the due date 14 days later than the current due date, counts it in `loan.renewals` (starting at 0) and returns the loan. It raises `LoanError` when the loan was already renewed twice, was returned, is overdue (today is after the due date), or another member has a hold on the book.',
     '''
     class T(unittest.TestCase):
         def test(self):
             lib = sample()
             loan = lib.loans.borrow(B, 1, DAY)
             self.assertEqual(loan.renewals, 0)
             self.assertEqual(lib.loans.renew(loan.id, days(14)).due, days(28))
             self.assertEqual(lib.loans.renew(loan.id, days(14)).renewals, 2)
             with self.assertRaises(LoanError):
                 lib.loans.renew(loan.id, days(14))
             late = lib.loans.borrow(A, 2, DAY)
             with self.assertRaises(LoanError):
                 lib.loans.renew(late.id, days(15))
             lib.loans.return_(late.id, days(1))
             with self.assertRaises(LoanError):
                 lib.loans.renew(late.id, days(1))
             held = lib.loans.borrow(A, 2, days(2))
             lib.holds.place(A, 3, days(2))
             with self.assertRaises(LoanError):
                 lib.loans.renew(held.id, days(3))
     '''),
    ('R3', 'holds queue',
     '`Library.holds.place(isbn, member_id, today)` queues a member for a book; it raises `LoanError` if a copy is free to borrow, if the member already holds it, or if the member has it on loan. `holds.queue(isbn)` returns member ids in order and `holds.cancel(isbn, member_id)` removes one. A returned copy is kept for the first in the queue: only that member can borrow it (others get `LoanError`), and borrowing removes their hold. Copies not needed for the queue stay free.',
     '''
     class T(unittest.TestCase):
         def test(self):
             lib = sample()
             with self.assertRaises(LoanError):
                 lib.holds.place(B, 2, DAY)
             loan = lib.loans.borrow(B, 1, DAY)
             with self.assertRaises(LoanError):
                 lib.holds.place(B, 1, DAY)
             lib.holds.place(B, 2, DAY)
             lib.holds.place(B, 3, DAY)
             with self.assertRaises(LoanError):
                 lib.holds.place(B, 2, DAY)
             self.assertEqual(lib.holds.queue(B), [2, 3])
             lib.loans.return_(loan.id, days(1))
             with self.assertRaises(LoanError):
                 lib.loans.borrow(B, 3, days(1))
             with self.assertRaises(LoanError):
                 lib.loans.borrow(B, 1, days(1))
             lib.loans.borrow(B, 2, days(1))
             self.assertEqual(lib.holds.queue(B), [3])
             lib.holds.cancel(B, 3)
             self.assertEqual(lib.holds.queue(B), [])
     '''),
    ('R4', 'overdue report',
     '`libra.reports.overdue(lib, today)` returns a list of dicts with keys `member` (name), `title`, `due` (ISO date string) and `days` (int, above 0) for unreturned loans past their due date, sorted by days, most first, then member name.',
     '''
     class T(unittest.TestCase):
         def test(self):
             lib = sample()
             lib.loans.borrow(A, 1, DAY)
             lib.loans.borrow(C, 2, DAY)
             lib.loans.borrow(B, 3, days(-3))
             done = lib.loans.borrow(C, 3, days(-30))
             lib.loans.return_(done.id, DAY)
             rows = reports.overdue(lib, days(16))
             self.assertEqual([(r["member"], r["days"]) for r in rows], [("Mia", 5), ("Abel", 2), ("Zoe", 2)])
             self.assertEqual(rows[0]["title"], "Ant Hills")
             self.assertEqual(rows[0]["due"], days(11).isoformat())
             self.assertEqual(reports.overdue(lib, days(11)), [])
     '''),
    ('R5', 'blocking members with very late loans',
     '`borrow` and `renew` raise `LoanError` while the member has any unreturned loan more than 14 days overdue.',
     '''
     class T(unittest.TestCase):
         def test(self):
             lib = sample()
             old = lib.loans.borrow(A, 1, DAY)
             lib.loans.borrow(C, 1, days(28))
             other = lib.loans.borrow(C, 1, days(28))
             with self.assertRaises(LoanError):
                 lib.loans.borrow(C, 1, days(29))
             with self.assertRaises(LoanError):
                 lib.loans.renew(other.id, days(29))
             lib.loans.return_(old.id, days(29))
             lib.loans.borrow(C, 1, days(29))
             lib.loans.renew(other.id, days(29))
     '''),
    ('R6', 'CSV export of loans',
     'New module `libra/export.py`: `loans_csv(lib)` returns CSV text with the header `loan_id,member,title,start,due,returned`, one row per loan ordered by loan id, ISO dates, `returned` empty while open, standard CSV quoting, every line ending in "\\n".',
     '''
     class T(unittest.TestCase):
         def test(self):
             from libra import export
             lib = sample()
             one = lib.loans.borrow(C, 1, DAY)
             lib.loans.borrow(A, 2, DAY)
             lib.loans.return_(one.id, days(2))
             text = export.loans_csv(lib)
             self.assertNotIn("\\r", text)
             self.assertTrue(text.endswith("\\n"))
             rows = list(csv.reader(io.StringIO(text)))
             self.assertEqual(rows[0], "loan_id,member,title,start,due,returned".split(","))
             self.assertEqual(rows[1], ["1", "Zoe", 'Bee, "Queen"', "2030-03-01", "2030-03-15", "2030-03-03"])
             self.assertEqual(rows[2][-1], "")
             self.assertEqual(len(rows), 3)
     '''),
    ('R7', 'saving holds and renewals',
     '`storage.save` and `storage.load` keep the hold queues and renewal counts; database files written by the current version, without them, must still load.',
     '''
     class T(unittest.TestCase):
         def test(self):
             lib = sample()
             loan = lib.loans.borrow(B, 1, DAY)
             lib.loans.renew(loan.id, DAY)
             lib.holds.place(B, 3, DAY)
             lib.holds.place(B, 2, DAY)
             with tempfile.TemporaryDirectory() as t:
                 p = os.path.join(t, "db.json")
                 storage.save(lib, p)
                 new = storage.load(p)
                 self.assertEqual(new.holds.queue(B), [3, 2])
                 self.assertEqual(new.loans.get(loan.id).renewals, 1)
                 old = {"books": [{"isbn": A, "title": "T", "author": "U", "copies": 1, "tags": []}],
                        "members": [{"id": 1, "name": "N", "email": "n@x.org", "active": True}],
                        "loans": [{"id": 1, "isbn": A, "member_id": 1, "start": "2030-01-01", "due": "2030-01-15", "returned": None}]}
                 with open(p, "w") as f:
                     json.dump(old, f)
                 back = storage.load(p)
                 self.assertEqual(back.holds.queue(A), [])
                 self.assertEqual(back.loans.get(1).renewals, 0)
     '''),
    ('R8', 'new command line commands',
     'The command line gets `renew LOAN_ID`, `hold ISBN MEMBER_ID` and `overdue`, which prints one line per row as `member | title | due | days`. Rule violations print `error: <message>` to stderr and exit with 1.',
     '''
     class T(unittest.TestCase):
         def call(self, db, day, *args):
             out, err = io.StringIO(), io.StringIO()
             with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                 code = cli.main(["--db", db, "--today", day.isoformat(), *args])
             return code, out.getvalue(), err.getvalue()

         def test(self):
             with tempfile.TemporaryDirectory() as t:
                 db = os.path.join(t, "db.json")
                 storage.save(sample(), db)
                 self.assertEqual(self.call(db, DAY, "borrow", B, "1")[0], 0)
                 self.assertEqual(self.call(db, DAY, "renew", "1")[0], 0)
                 self.assertEqual(self.call(db, DAY, "hold", B, "2")[0], 0)
                 code, _, err = self.call(db, DAY, "renew", "1")
                 self.assertEqual(code, 1)
                 self.assertIn("error:", err)
                 code, out, _ = self.call(db, days(30), "overdue")
                 self.assertEqual(code, 0)
                 self.assertIn("Zoe | Ant Hills | %s | 2" % days(28).isoformat(), out)
     '''),
]

LIBRA_REF = [
    ('libra/models.py', '    returned: datetime.date = None\n', '    returned: datetime.date = None\n    renewals: int = 0\n'),
    ('libra/library.py', 'self.members)\n', 'self.members)\n        self.holds = Holds(self.loans)\n        self.loans.holds = self.holds\n'),
    ('libra/library.py', 'from .catalog', 'from .holds import Holds\nfrom .catalog'),
    ('libra/loans.py', '            raise LoanError("no copy of %s available" % isbn)\n', '''            raise LoanError("no copy of %s available" % isbn)
        self._blocked(member_id, today)
        queue = self.holds.queue(isbn)
        if member_id not in queue[:self.available(isbn)] and self.available(isbn) <= len(queue):
            raise LoanError("reserved")
        if member_id in queue:
            self.holds.cancel(isbn, member_id)
'''),
    ('libra/loans.py', '    def return_(', '''    def _blocked(self, member_id, today):
        if any(l.member_id == member_id and (today - l.due).days > 14 for l in self.active()):
            raise LoanError("blocked")

    def renew(self, loan_id, today):
        l = self.get(loan_id)
        self._blocked(l.member_id, today)
        if l.renewals >= 2 or l.returned or today > l.due or any(m != l.member_id for m in self.holds.queue(l.isbn)):
            raise LoanError("cannot renew")
        l.renewals += 1
        l.due += datetime.timedelta(days=policy.LOAN_DAYS)
        return l

    def return_('''),
    ('libra/holds.py', None, '''from .errors import LoanError


class Holds:
    def __init__(self, loans):
        self.loans, self.queues = loans, {}

    def queue(self, isbn):
        return list(self.queues.get(isbn, []))

    def place(self, isbn, member_id, today):
        self.loans.members.get(member_id)
        q = self.queues.get(isbn, [])
        if self.loans.available(isbn) > len(q) or member_id in q or any(l.isbn == isbn and l.member_id == member_id for l in self.loans.active()):
            raise LoanError("cannot hold")
        self.queues.setdefault(isbn, []).append(member_id)

    def cancel(self, isbn, member_id):
        if member_id in self.queues.get(isbn, []):
            self.queues[isbn].remove(member_id)
'''),
    ('libra/catalog.py', '        found = [b for b in self.books.values() if query in b.title]\n', '''        import unicodedata
        def f(s):
            return "".join(c for c in unicodedata.normalize("NFKD", s.casefold()) if not unicodedata.combining(c))
        found = sorted((b for b in self.books.values() if all(any(f(w) in f(x) for x in [b.title, b.author, *b.tags]) for w in query.split())), key=lambda b: (b.title, b.isbn))
'''),
    ('libra/reports.py', 'def popular', '''def overdue(lib, today):
    rows = [{"member": lib.members.get(l.member_id).name, "title": lib.catalog.get(l.isbn).title, "due": l.due.isoformat(), "days": (today - l.due).days} for l in lib.loans.active() if today > l.due]
    return sorted(rows, key=lambda r: (-r["days"], r["member"]))


def popular'''),
    ('libra/export.py', None, '''import csv, io


def loans_csv(lib):
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\\n")
    w.writerow("loan_id member title start due returned".split())
    for l in sorted(lib.loans.loans.values(), key=lambda l: l.id):
        w.writerow([l.id, lib.members.get(l.member_id).name, lib.catalog.get(l.isbn).title, l.start, l.due, l.returned or ""])
    return out.getvalue()
'''),
    ('libra/storage.py', '"returned": l.returned.isoformat() if l.returned else None}', '"returned": l.returned.isoformat() if l.returned else None, "renewals": l.renewals}'),
    ('libra/storage.py', '    }\n\n\ndef save', '        "holds": lib.holds.queues,\n    }\n\n\ndef save'),
    ('libra/storage.py', '_date(l["returned"]))\n', '_date(l["returned"]), l.get("renewals", 0))\n    lib.holds.queues.update(data.get("holds", {}))\n'),
    ('libra/cli.py', '    sub.add_parser("report")\n', '''    sub.add_parser("report")
    sub.add_parser("overdue")
    c = sub.add_parser("renew")
    c.add_argument("loan", type=int)
    c = sub.add_parser("hold")
    c.add_argument("isbn"), c.add_argument("member", type=int)
'''),
    ('libra/cli.py', '    elif args.command == "report":\n', '''    elif args.command == "renew":
        lib.loans.renew(args.loan, args.today)
    elif args.command == "hold":
        lib.holds.place(args.isbn, args.member, args.today)
    elif args.command == "overdue":
        for r in reports.overdue(lib, args.today):
            print("%s | %s | %s | %d" % (r["member"], r["title"], r["due"], r["days"]))
    elif args.command == "report":
'''),
]

# ---------------------------------------------------------------- quill: defects and additions in a query interpreter
QUILL = {
    'quill/__init__.py': '',
    'quill/log.py': 'import logging\n\nlog = logging.getLogger("quill")\n',
    'quill/errors.py': d('''
        class QueryError(Exception):
            """A query that cannot be read or run."""
        '''),
    'quill/lexer.py': d('''
        """Text to tokens."""
        from collections import namedtuple

        from .errors import QueryError

        Token = namedtuple("Token", "kind value")
        KEYWORDS = {"where", "select", "sort", "by", "asc", "desc", "and", "or", "true", "false"}
        OPERATORS = ("==", "!=", "<=", ">=", "<", ">")
        PUNCT = ","


        def tokenize(text):
            tokens, i = [], 0
            while i < len(text):
                ch = text[i]
                if ch.isspace():
                    i += 1
                elif ch.isalpha() or ch == "_":
                    j = i
                    while j < len(text) and (text[j].isalnum() or text[j] == "_"):
                        j += 1
                    word = text[i:j]
                    tokens.append(Token("keyword" if word in KEYWORDS else "name", word))
                    i = j
                elif ch.isdigit():
                    j = i
                    while j < len(text) and (text[j].isdigit() or text[j] == "."):
                        j += 1
                    part = text[i:j]
                    tokens.append(Token("number", float(part) if "." in part else int(part)))
                    i = j
                elif ch in "\\"'":
                    j = text.find(ch, i + 1)
                    if j < 0:
                        j = len(text)
                    tokens.append(Token("string", text[i + 1:j]))
                    i = j + 1
                else:
                    for op in OPERATORS:
                        if text.startswith(op, i):
                            tokens.append(Token("op", op))
                            i += len(op)
                            break
                    else:
                        if ch in PUNCT:
                            tokens.append(Token("punct", ch))
                            i += 1
                        else:
                            raise QueryError("unexpected character %r" % ch)
            tokens.append(Token("end", None))
            return tokens
        '''),
    'quill/nodes.py': d('''
        """The tree of a parsed query."""
        from dataclasses import dataclass, field


        @dataclass
        class Literal:
            value: object


        @dataclass
        class Field:
            name: str


        @dataclass
        class Compare:
            op: str
            left: object
            right: object


        @dataclass
        class Logic:
            op: str
            left: object
            right: object


        @dataclass
        class Query:
            where: object = None
            select: list = field(default_factory=list)
            sort: str = None
            descending: bool = False
        '''),
    'quill/parser.py': d('''
        """Tokens to a Query."""
        from . import nodes
        from .errors import QueryError
        from .lexer import tokenize
        from .log import log


        class Parser:
            def __init__(self, text):
                self.tokens = tokenize(text)
                self.pos = 0

            @property
            def token(self):
                return self.tokens[self.pos]

            def take(self, kind=None, value=None):
                token = self.token
                if (kind and token.kind != kind) or (value is not None and token.value != value):
                    raise QueryError("expected %s, found %r" % (value or kind, token.value))
                self.pos += 1
                return token

            def accept(self, kind, value=None):
                if self.token.kind == kind and (value is None or self.token.value == value):
                    return self.take()
                return None

            def parse(self):
                query = nodes.Query()
                if self.accept("keyword", "where"):
                    query.where = self.expression()
                if self.accept("keyword", "select"):
                    query.select.append(nodes.Field(self.take("name").value))
                    while self.accept("punct", ","):
                        query.select.append(nodes.Field(self.take("name").value))
                if self.accept("keyword", "sort"):
                    self.take("keyword", "by")
                    query.sort = self.take("name").value
                    if self.accept("keyword", "desc"):
                        query.descending = True
                    else:
                        self.accept("keyword", "asc")
                self.take("end")
                log.debug("parsed %s", query)
                return query

            def expression(self):
                left = self.comparison()
                while self.token.kind == "keyword" and self.token.value in ("and", "or"):
                    op = self.take().value
                    left = nodes.Logic(op, left, self.comparison())
                return left

            def comparison(self):
                left = self.value()
                if self.token.kind == "op":
                    op = self.take().value
                    return nodes.Compare(op, left, self.value())
                return left

            def value(self):
                token = self.take()
                if token.kind in ("number", "string"):
                    return nodes.Literal(token.value)
                if token.kind == "name":
                    return nodes.Field(token.value)
                if token.kind == "keyword" and token.value in ("true", "false"):
                    return nodes.Literal(token.value == "true")
                raise QueryError("unexpected %r" % token.value)


        def parse(text):
            return Parser(text).parse()
        '''),
    'quill/evaluator.py': d('''
        """The value of an expression for one record."""
        import operator

        from . import nodes
        from .errors import QueryError
        from .log import log

        COMPARE = {"==": operator.eq, "!=": operator.ne, "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}


        def evaluate(node, record):
            if isinstance(node, nodes.Literal):
                return node.value
            if isinstance(node, nodes.Field):
                return record.get(node.name)
            if isinstance(node, nodes.Compare):
                try:
                    return COMPARE[node.op](evaluate(node.left, record), evaluate(node.right, record))
                except TypeError as exc:
                    raise QueryError("cannot compare: %s" % exc) from None
            if isinstance(node, nodes.Logic):
                left = bool(evaluate(node.left, record))
                if node.op == "and":
                    return left and bool(evaluate(node.right, record))
                return left or bool(evaluate(node.right, record))
            raise QueryError("unknown node %r" % node)


        def matches(node, record):
            result = bool(evaluate(node, record))
            log.debug("%s -> %s", record.get("name", "?"), result)
            return result
        '''),
    'quill/engine.py': d('''
        """Runs a query over a list of records (dicts)."""
        from .evaluator import matches
        from .log import log
        from .parser import parse


        def run(text, records):
            query = parse(text)
            rows = [r for r in records if query.where is None or matches(query.where, r)]
            if query.sort:
                rows.sort(key=lambda r: r.get(query.sort), reverse=query.descending)
            if query.select:
                rows = [{f.name: r.get(f.name) for f in query.select} for r in rows]
            else:
                rows = [dict(r) for r in rows]
            log.debug("%d of %d records", len(rows), len(records))
            return rows
        '''),
    'quill/formatter.py': d('''
        """Rows as a text table."""


        def table(rows):
            if not rows:
                return "(no rows)"
            names = list(rows[0])
            widths = [max(len(n), *(len(str(r.get(n))) for r in rows)) for n in names]
            lines = [" | ".join(n.ljust(w) for n, w in zip(names, widths))]
            lines.append("-+-".join("-" * w for w in widths))
            for r in rows:
                lines.append(" | ".join(str(r.get(n)).ljust(w) for n, w in zip(names, widths)))
            return "\\n".join(lines)
        '''),
    'quill/loader.py': d('''
        """Records from a JSON lines file."""
        import json

        from .errors import QueryError


        def load(path):
            records = []
            with open(path, encoding="utf-8") as src:
                for number, line in enumerate(src, 1):
                    if not line.strip():
                        continue
                    try:
                        records.append(json.loads(line))
                    except ValueError:
                        raise QueryError("%s:%d is not JSON" % (path, number)) from None
            return records
        '''),
    'quill/cli.py': d('''
        import sys

        from .engine import run
        from .errors import QueryError
        from .formatter import table
        from .loader import load


        def main(argv=None):
            argv = sys.argv[1:] if argv is None else argv
            if len(argv) != 2:
                print("usage: quill FILE QUERY", file=sys.stderr)
                return 2
            try:
                print(table(run(argv[1], load(argv[0]))))
            except (QueryError, OSError) as exc:
                print("error: %s" % exc, file=sys.stderr)
                return 1
            return 0


        if __name__ == "__main__":
            sys.exit(main())
        '''),
    'tests/__init__.py': NOISE,
    'tests/test_core.py': d('''
        import unittest

        from quill.engine import run
        from quill.errors import QueryError
        from quill.formatter import table

        PEOPLE = [{"name": "ana", "age": 31, "city": "Recife"}, {"name": "bo", "age": 19, "city": "Natal"}, {"name": "cy", "age": 45, "city": "Recife"}]


        class Core(unittest.TestCase):
            def test_where_sort_select(self):
                self.assertEqual(run('where age > 20 select name sort by name desc', PEOPLE), [{"name": "cy"}, {"name": "ana"}])

            def test_logic(self):
                self.assertEqual(len(run('where city == "Recife" and age < 40', PEOPLE)), 1)

            def test_errors(self):
                for bad in ("where", "where age >", "select", "sort name", "where age ? 1"):
                    with self.subTest(bad), self.assertRaises(QueryError):
                        run(bad, PEOPLE)

            def test_table(self):
                self.assertIn("ana", table(run("select name, age", PEOPLE)))
        '''),
    'tests/test_bulk.py': d('''
        import unittest

        from quill.engine import run

        ROWS = [{"name": "p%03d" % i, "age": 18 + i % 50, "score": (i * 37) % 101} for i in range(400)]


        class Bulk(unittest.TestCase):
            def test_thresholds(self):
                for limit in (10, 50, 90):
                    rows = run("where score > %d and age >= 30 sort by score" % limit, ROWS)
                    self.assertTrue(all(r["score"] > limit for r in rows))
        '''),
    'README.md': '# quill\n\nA tiny query language over JSON lines: `python -m quill.cli FILE "where age > 30 select name"`. Tests: `python -m unittest discover -s tests -t .`\n',
}

H_QUILL = d('''
    import unittest
    from quill.engine import run
    from quill.errors import QueryError

    R = [{"name": "ana", "age": 31, "city": "Recife", "n": 1}, {"name": "bo", "age": 19, "city": "Natal", "n": 2},
         {"name": "cy", "age": 45, "city": "Recife", "n": 3}, {"name": "di", "city": None, "n": 4}]


    def names(q, rows=R):
        return [r["name"] for r in run(q, rows)]
    ''')

QUILL_FEATURES = [
    ('R1', 'escapes in strings',
     'Strings support the escapes `\\"`, `\\\'`, `\\\\`, `\\n` and `\\t`. An unterminated string raises `QueryError`.',
     r'''
     class T(unittest.TestCase):
         def test(self):
             rows = [{"name": 'a "b" \\ c\n\td\''}]
             self.assertEqual(len(run('where name == "a \\"b\\" \\\\ c\\n\\td\\\'"', rows)), 1)
             with self.assertRaises(QueryError):
                 run('where name == "abc', rows)
     '''),
    ('R2', 'operator precedence',
     '`and` binds tighter than `or`; comparisons bind tighter than both.',
     '''
     class T(unittest.TestCase):
         def test(self):
             self.assertEqual(names('where name == "bo" or city == "Recife" and n > 1'), ["bo", "cy"])
             self.assertEqual(names('where n == 1 or n == 2 and n == 9 or n == 4'), ["ana", "di"])
     '''),
    ('R3', 'not and parentheses',
     'Add `not` (tighter than `and`, looser than comparisons) and parentheses.',
     '''
     class T(unittest.TestCase):
         def test(self):
             self.assertEqual(names('where (n == 1 or n == 2) and city == "Natal"'), ["bo"])
             self.assertEqual(names('where not n == 1 and n < 3'), ["bo"])
             self.assertEqual(names('where not (n < 3 or n == 4)'), ["cy"])
             self.assertEqual(names('where not not n == 3'), ["cy"])
             with self.assertRaises(QueryError):
                 run('where (n == 1', R)
     '''),
    ('R4', 'membership tests',
     'Add `X in [a, b, c]` and `X not in [...]` with list literals of numbers, strings, `true`, `false` or `null`; the list may be empty.',
     '''
     class T(unittest.TestCase):
         def test(self):
             self.assertEqual(names('where n in [1, 3]'), ["ana", "cy"])
             self.assertEqual(names('where city not in ["Recife", null]'), ["bo"])
             self.assertEqual(names('where n in []'), [])
             self.assertEqual(names('where n in [2] or name in ["di"]'), ["bo", "di"])
     '''),
    ('R5', 'missing values',
     'Add the literal `null`. A missing field equals `null`. Comparisons `<`, `<=`, `>`, `>=` involving a missing or null value are false instead of an error.',
     '''
     class T(unittest.TestCase):
         def test(self):
             self.assertEqual(names('where age == null'), ["di"])
             self.assertEqual(names('where age != null'), ["ana", "bo", "cy"])
             self.assertEqual(names('where age > 20'), ["ana", "cy"])
             self.assertEqual(names('where age <= 20'), ["bo"])
             self.assertEqual(names('where missing >= 0'), [])
     '''),
    ('R6', 'filters and aliases in select',
     'In `select`, a field may be followed by filters and an alias: `select name | upper as who, city | default("?") | lower`. Filters: `upper`, `lower`, `len`, `default(LITERAL)` (replaces null or missing). `upper`, `lower` and `len` of null give null. Without `as`, the column keeps the field name.',
     '''
     class T(unittest.TestCase):
         def test(self):
             got = run('where n >= 3 select name | upper as who, city | default("?") | lower, age | default(0) as years, city | len as size', R)
             self.assertEqual(got, [{"who": "CY", "city": "recife", "years": 45, "size": 6}, {"who": "DI", "city": "?", "years": 0, "size": None}])
             with self.assertRaises(QueryError):
                 run('select name | nope', R)
     '''),
    ('R7', 'sorting by several keys',
     '`sort by a desc, b` sorts by several keys, each ascending or descending, keeping the input order of ties. Null or missing values come last in both directions.',
     '''
     class T(unittest.TestCase):
         def test(self):
             self.assertEqual(names('sort by city desc, n desc'), ["cy", "ana", "bo", "di"])
             self.assertEqual(names('sort by city, age desc'), ["bo", "cy", "ana", "di"])
             self.assertEqual(names('sort by age'), ["bo", "ana", "cy", "di"])
             self.assertEqual(names('sort by age desc'), ["cy", "ana", "bo", "di"])
             self.assertEqual(names('sort by city'), ["bo", "ana", "cy", "di"])
     '''),
    ('R8', 'limit and offset',
     'Add `limit N` with an optional `offset M`, written after `sort by` and applied after sorting.',
     '''
     class T(unittest.TestCase):
         def test(self):
             self.assertEqual(names('sort by n desc limit 2'), ["di", "cy"])
             self.assertEqual(names('sort by n limit 2 offset 1'), ["bo", "cy"])
             self.assertEqual(names('limit 10 offset 3'), ["di"])
             self.assertEqual(names('where n > 1 limit 0'), [])
             with self.assertRaises(QueryError):
                 run('limit x', R)
     '''),
    ('R9', 'error positions',
     'Every `QueryError` raised while reading a query has attributes `line` and `col` (both from 1) of the offending character or token (end of input: one past the last character), and its message contains `line L, column C`.',
     '''
     class T(unittest.TestCase):
         def at(self, q, line, col):
             with self.assertRaises(QueryError) as c:
                 run(q, R)
             self.assertEqual((c.exception.line, c.exception.col), (line, col))
             self.assertIn("line %d, column %d" % (line, col), str(c.exception))

         def test(self):
             self.at("where n ? 1", 1, 9)
             self.at("where n == 1\\nselect name,\\n  5", 3, 3)
             self.at("where n ==", 1, 11)
             self.at("select name sort name", 1, 18)
     '''),
]

QUILL_REF = [
    ('quill/errors.py', None, '''class QueryError(Exception):
    """A query that cannot be read or run."""

    def __init__(self, message, line=None, col=None):
        self.line, self.col = line, col
        super().__init__(message if line is None else "%s at line %d, column %d" % (message, line, col))
'''),
    ('quill/lexer.py', None, r'''import re
from collections import namedtuple

from .errors import QueryError

Token = namedtuple("Token", "kind value line col")
KEYWORDS = {"where", "select", "sort", "by", "asc", "desc", "and", "or", "true", "false", "not", "in", "null", "as", "limit", "offset"}
PATTERN = re.compile(r"""(?P<space>\s+)|(?P<name>[^\W\d]\w*)|(?P<number>\d+(\.\d+)?)|(?P<string>"(\\.|[^"\\])*"|'(\\.|[^'\\])*')|(?P<op>==|!=|<=|>=|<|>)|(?P<punct>[,()\[\]|])""", re.S)


def where(text, i):
    return text.count("\n", 0, i) + 1, i - text.rfind("\n", 0, i)


def tokenize(text):
    tokens, i = [], 0
    while i < len(text):
        m = PATTERN.match(text, i)
        if not m:
            raise QueryError("unexpected character %r" % text[i], *where(text, i))
        kind, value = m.lastgroup, m.group()
        if kind == "name" and value in KEYWORDS:
            kind = "keyword"
        elif kind == "number":
            value = float(value) if "." in value else int(value)
        elif kind == "string":
            value = re.sub(r"\\(.)", lambda x: {"n": "\n", "t": "\t"}.get(x[1], x[1]), value[1:-1], flags=re.S)
        if kind != "space":
            tokens.append(Token(kind, value, *where(text, i)))
        i = m.end()
    tokens.append(Token("end", None, *where(text, len(text))))
    return tokens
'''),
    ('quill/parser.py', None, '''from . import nodes
from .errors import QueryError
from .lexer import tokenize


class Parser:
    def __init__(self, text):
        self.tokens, self.pos = tokenize(text), 0

    @property
    def token(self):
        return self.tokens[self.pos]

    def fail(self, what):
        raise QueryError("expected %s" % what, self.token.line, self.token.col)

    def take(self, kind, value=None):
        t = self.token
        if t.kind != kind or (value is not None and t.value != value):
            self.fail(value or kind)
        self.pos += 1
        return t

    def accept(self, kind, value):
        if self.token.kind == kind and self.token.value == value:
            return self.take(kind)

    def word(self, w):
        return self.accept("keyword", w)

    def parse(self):
        q = nodes.Query()
        if self.word("where"):
            q.where = self.either()
        if self.word("select"):
            q.select.append(self.column())
            while self.accept("punct", ","):
                q.select.append(self.column())
        if self.word("sort"):
            self.take("keyword", "by")
            q.sort = [self.key()]
            while self.accept("punct", ","):
                q.sort.append(self.key())
        if self.word("limit"):
            q.limit = self.integer()
            if self.word("offset"):
                q.offset = self.integer()
        self.take("end")
        return q

    def integer(self):
        if not isinstance(self.token.value, int):
            self.fail("a whole number")
        return self.take("number").value

    def key(self):
        name = self.take("name").value
        down = bool(self.word("desc"))
        if not down:
            self.word("asc")
        return name, down

    def column(self):
        name = self.take("name").value
        filters = []
        while self.accept("punct", "|"):
            if self.token.value not in ("upper", "lower", "len", "default"):
                self.fail("a filter")
            f, arg = self.take("name").value, None
            if f == "default":
                self.take("punct", "(")
                arg = self.literal()
                self.take("punct", ")")
            filters.append((f, arg))
        return name, filters, self.take("name").value if self.word("as") else name

    def either(self):
        left = self.both()
        while self.word("or"):
            left = nodes.Logic("or", left, self.both())
        return left

    def both(self):
        left = self.negation()
        while self.word("and"):
            left = nodes.Logic("and", left, self.negation())
        return left

    def negation(self):
        if self.word("not"):
            return nodes.Logic("not", self.negation(), None)
        return self.comparison()

    def comparison(self):
        left = self.value()
        if self.token.kind == "op":
            return nodes.Compare(self.take("op").value, left, self.value())
        negate = self.word("not")
        if negate:
            self.take("keyword", "in")
        if negate or self.word("in"):
            self.take("punct", "[")
            items = []
            while not self.accept("punct", "]"):
                items.append(self.literal())
                if not self.accept("punct", ","):
                    self.take("punct", "]")
                    break
            return nodes.Compare("not in" if negate else "in", left, nodes.Literal(items))
        return left

    def literal(self):
        t = self.token
        if t.kind in ("number", "string"):
            self.pos += 1
            return t.value
        if t.kind == "keyword" and t.value in ("true", "false", "null"):
            self.pos += 1
            return {"true": True, "false": False, "null": None}[t.value]
        self.fail("a value")

    def value(self):
        if self.accept("punct", "("):
            inner = self.either()
            self.take("punct", ")")
            return inner
        if self.token.kind == "name":
            return nodes.Field(self.take("name").value)
        return nodes.Literal(self.literal())


def parse(text):
    return Parser(text).parse()
'''),
    ('quill/nodes.py', '    sort: str = None\n    descending: bool = False\n', '    sort: list = field(default_factory=list)\n    limit: int = None\n    offset: int = 0\n'),
    ('quill/evaluator.py', 'COMPARE = {', 'COMPARE = {"in": lambda a, b: a in b, "not in": lambda a, b: a not in b, '),
    ('quill/evaluator.py', '        try:\n            return COMPARE[node.op](evaluate(node.left, record), evaluate(node.right, record))\n', '''        try:
            a, b = evaluate(node.left, record), evaluate(node.right, record)
            if node.op in ("<", "<=", ">", ">=") and (a is None or b is None):
                return False
            return COMPARE[node.op](a, b)
'''),
    ('quill/evaluator.py', '        left = bool(evaluate(node.left, record))\n', '        left = bool(evaluate(node.left, record))\n        if node.op == "not":\n            return not left\n'),
    ('quill/engine.py', None, '''from .evaluator import matches
from .parser import parse


def apply(value, filters):
    for f, arg in filters:
        if f == "default":
            value = arg if value is None else value
        elif value is not None:
            value = {"upper": str.upper, "lower": str.lower, "len": len}[f](value)
    return value


def run(text, records):
    q = parse(text)
    rows = [r for r in records if q.where is None or matches(q.where, r)]
    for name, down in reversed(q.sort):
        some = sorted((r for r in rows if r.get(name) is not None), key=lambda r: r[name], reverse=down)
        rows = some + [r for r in rows if r.get(name) is None]
    rows = rows[q.offset:None if q.limit is None else q.offset + q.limit]
    if q.select:
        return [{alias: apply(r.get(n), fs) for n, fs, alias in q.select} for r in rows]
    return [dict(r) for r in rows]
'''),
]

# ---------------------------------------------------------------- tally: two small changes
TALLY = {
    'tally/__init__.py': '',
    'tally/stats.py': d('''
        def mean(values):
            return sum(values) / len(values)


        def median(values):
            ordered = sorted(values)
            return ordered[len(ordered) // 2]
        '''),
    'tally/cli.py': d('''
        import sys

        from .stats import mean, median


        def main(argv=None):
            argv = sys.argv[1:] if argv is None else argv
            values = [float(a) for a in argv]
            print("mean %g" % mean(values))
            print("median %g" % median(values))
            return 0


        if __name__ == "__main__":
            sys.exit(main())
        '''),
    'tests/__init__.py': '',
    'tests/test_core.py': d('''
        import unittest

        from tally.stats import mean, median


        class Core(unittest.TestCase):
            def test_values(self):
                self.assertEqual(mean([1, 2, 3]), 2)
                self.assertEqual(median([3, 1, 2]), 2)
        '''),
    'README.md': '# tally\n\n`python -m tally.cli 1 2 3`. Tests: `python -m unittest discover -s tests -t .`\n',
}
H_TALLY = 'import contextlib, io, json, unittest\nfrom tally import cli\nfrom tally.stats import median\n'
TALLY_FEATURES = [
    ('R1', 'median of an even number of values', '`median` of an even number of values is the mean of the two middle ones.',
     '''
     class T(unittest.TestCase):
         def test(self):
             self.assertEqual(median([4, 1, 3, 2]), 2.5)
             self.assertEqual(median([5, 1, 9]), 5)
     '''),
    ('R2', 'JSON output option', 'The command line accepts `--json` before the numbers and then prints only one JSON object with the keys `mean` and `median`.',
     '''
     class T(unittest.TestCase):
         def test(self):
             out = io.StringIO()
             with contextlib.redirect_stdout(out):
                 self.assertEqual(cli.main(["--json", "1", "2", "6"]), 0)
             self.assertEqual(json.loads(out.getvalue()), {"mean": 3, "median": 2})
     '''),
]
TALLY_REF = [
    ('tally/stats.py', '    return ordered[len(ordered) // 2]\n', '    return (ordered[(len(ordered) - 1) // 2] + ordered[len(ordered) // 2]) / 2\n'),
    ('tally/cli.py', '    values = [float(a) for a in argv]\n', '''    if argv[:1] == ["--json"]:
        import json
        values = [float(a) for a in argv[1:]]
        print(json.dumps({"mean": mean(values), "median": median(values)}))
        return 0
    values = [float(a) for a in argv]
'''),
]

TASKS = {
    'libra': dict(files=LIBRA, head=H_LIBRA, features=LIBRA_FEATURES, ref=LIBRA_REF,
                  intro='This project is a small lending library. Add the following eight features.'),
    'quill': dict(files=QUILL, head=H_QUILL, features=QUILL_FEATURES, ref=QUILL_REF,
                  intro='This project is a small query language. Fix and extend it as follows.'),
    'tally': dict(files=TALLY, head=H_TALLY, features=TALLY_FEATURES, ref=TALLY_REF,
                  intro='This project prints simple statistics. Make these two changes.'),
}


def request(name):
    t = TASKS[name]
    body = ' '.join('%s (%s): %s' % (i, title, text) for i, title, text, _ in t['features'])
    return '%s %s Keep the existing tests passing and add tests for what you change. Do not ask me questions: decide anything not stated.' % (t['intro'], body)


def write(files, root):
    for path, text in files.items():
        p = pathlib.Path(root) / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8', newline='\n')


def suite(root, *args):
    try:
        return subprocess.run([sys.executable, '-B', '-m', 'unittest', *args], cwd=root, capture_output=True, text=True, errors='replace', timeout=180)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, '', 'timeout')


def grade(name, project, scratch):
    """(original suite passes, {requirement id: hidden test passes}). Works on a throwaway copy."""
    t = TASKS[name]
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        g = pathlib.Path(tmp) / 'g'
        shutil.copytree(project, g, ignore=shutil.ignore_patterns('.git', '.agents', 'plans', 'tests', '__pycache__'))
        write({k: v for k, v in t['files'].items() if k.startswith('tests/')}, g)
        old = suite(g, 'discover', '-s', 'tests', '-t', '.').returncode == 0
        hidden = {}
        for i, _, _, code in t['features']:
            write({'accept_%s.py' % i: t['head'] + '\n\n' + d(code) }, g)
            hidden[i] = suite(g, 'accept_%s' % i).returncode == 0
        return old, hidden


def apply_ref(name, root):
    for path, old, new in TASKS[name]['ref']:
        p = pathlib.Path(root) / path
        if old is None:
            write({path: new}, root)
            continue
        text = p.read_text(encoding='utf-8')
        assert text.count(old) == 1, (path, old)
        write({path: text.replace(old, new)}, root)


def main():
    for name in TASKS:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / 'p'
            write(TASKS[name]['files'], root)
            run = suite(root, 'discover', '-s', 'tests', '-t', '.')
            lines = sum(v.count('\n') for v in TASKS[name]['files'].values())
            base = grade(name, root, tmp)
            apply_ref(name, root)
            done = grade(name, root, tmp)
            print(name, 'lines', lines, 'output lines', len((run.stdout + run.stderr).splitlines()), 'request chars', len(request(name)))
            print('  base', base[0], [k for k, v in base[1].items() if v], 'reference', done[0], [k for k, v in done[1].items() if not v])


if __name__ == '__main__':
    main()
