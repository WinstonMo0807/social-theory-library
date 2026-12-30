"""Run with python -B -m unittest test_book_targets in tools/stl_mcp."""
import unittest
from uuid import uuid4

from book_targets import _links


class BookLinkTest(unittest.TestCase):
    def test_replacement_keeps_the_canonical_link_and_marks_preview_membership(self):
        old, new = uuid4(), uuid4()
        rows = _links([(old, "author", "approved")], [(str(new), "author", None)])
        self.assertEqual(rows[str(old)]["source"], "canonical")
        self.assertFalse(rows[str(old)]["in_preview"])
        self.assertEqual(rows[str(new)]["source"], "draft")
        self.assertTrue(rows[str(new)]["in_preview"])
        self.assertNotIn("link_status", rows[str(new)])

    def test_multiple_roles_and_changed_contribution_do_not_duplicate_a_person(self):
        person = uuid4()
        rows = _links([(person, "author", "approved"), (person, "editor", "candidate")],
                      [(str(person), "editor", None), (str(person), "editor", None)])
        self.assertEqual(list(rows), [str(person)])
        row = rows[str(person)]
        self.assertEqual(row["roles"], ["author", "editor"])
        self.assertEqual(row["preview_roles"], ["editor"])
        self.assertEqual(row["link_status"], {"author": "approved", "editor": "candidate"})

    def test_only_valid_identifiers_can_be_targets(self):
        self.assertEqual(_links([(None, "", None)], [("", "", None)]), {})
        with self.assertRaises(ValueError):
            _links([], [("同名作者", "author", None)])
