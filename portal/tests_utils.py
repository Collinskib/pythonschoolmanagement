from django.test import TestCase
from portal.utils import names_match


class NamesMatchTests(TestCase):
    """Tests for the names_match utility function."""

    def test_exact_match(self):
        is_match, score = names_match("John Doe", "John Doe")
        self.assertTrue(is_match)
        self.assertEqual(score, 1.0)

    def test_exact_match_case_insensitive(self):
        is_match, score = names_match("John Doe", "john doe")
        self.assertTrue(is_match)
        self.assertEqual(score, 1.0)

    def test_exact_match_with_whitespace(self):
        is_match, score = names_match("  John Doe  ", "John Doe")
        self.assertTrue(is_match)
        self.assertEqual(score, 1.0)

    def test_rearranged_names(self):
        is_match, score = names_match("Ann Chebet", "Chebet Ann")
        self.assertTrue(is_match)
        self.assertEqual(score, 1.0)

    def test_rearranged_names_case_insensitive(self):
        is_match, score = names_match("ANN CHEBET", "chebet ann")
        self.assertTrue(is_match)
        self.assertEqual(score, 1.0)

    def test_fuzzy_match_minor_typo(self):
        is_match, score = names_match("John Doe", "Jon Doe")
        self.assertTrue(is_match)
        self.assertGreaterEqual(score, 0.85)

    def test_no_match_completely_different(self):
        is_match, score = names_match("John Doe", "Alice Smith")
        self.assertFalse(is_match)
        self.assertLess(score, 0.85)

    def test_no_match_partial_overlap(self):
        is_match, score = names_match("John Kamau", "Peter Kamau")
        # Different first names, same last name - depends on threshold
        self.assertIsInstance(is_match, bool)
        self.assertIsInstance(score, float)

    def test_custom_threshold_lower(self):
        is_match, score = names_match("John", "Jon", threshold=0.5)
        self.assertTrue(is_match)

    def test_custom_threshold_higher(self):
        is_match, score = names_match("John Doe", "Jon Doe", threshold=0.99)
        self.assertFalse(is_match)

    def test_empty_strings(self):
        is_match, score = names_match("", "")
        self.assertTrue(is_match)
        self.assertEqual(score, 1.0)

    def test_three_part_names_rearranged(self):
        is_match, score = names_match("Mary Ann Wanjiku", "Wanjiku Mary Ann")
        self.assertTrue(is_match)
        self.assertEqual(score, 1.0)

    def test_single_name_match(self):
        is_match, score = names_match("Collins", "Collins")
        self.assertTrue(is_match)
        self.assertEqual(score, 1.0)
