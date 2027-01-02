"""The Czech texts keep the variables and HTML tags of the originals; pure, no bench needed."""

import csv
import re
import unittest
from collections import Counter
from pathlib import Path

CS = Path(__file__).parent / "translations" / "cs.csv"
MARKS = re.compile(r"\$\{[^}]*\}|\{[^{}\s]*\}|%\(\w+\)s|%s|</?[a-zA-Z]+")


class TestTranslations(unittest.TestCase):
    def test_marks_survive_translation(self):
        """A lost {0} hides a number or a name from the user, a changed %s breaks the message."""
        with CS.open(encoding="utf-8", newline="") as file:
            rows = list(csv.reader(file))
        self.assertEqual([row for row in rows if len(row) not in (2, 3) or not row[1].strip()], [])
        self.assertEqual([row for row in rows if Counter(MARKS.findall(row[0])) != Counter(MARKS.findall(row[1]))], [])
        keys = Counter((row[0], row[2] if len(row) > 2 else "") for row in rows)
        self.assertEqual([key for key, count in keys.items() if count > 1], [])


if __name__ == "__main__":
    unittest.main()
