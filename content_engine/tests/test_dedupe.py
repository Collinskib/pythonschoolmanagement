import unittest

from content_engine import dedupe


class TestNormalize(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(dedupe.normalize("  CBE Analyzer — Kenya! "),
                         "cbe analyzer kenya")

    def test_tokens_drop_geo_and_stopwords(self):
        self.assertEqual(dedupe.tokens("how to calculate cbe in kenya"),
                         {"calculate", "cbe"})


class TestFingerprint(unittest.TestCase):
    def test_same_intent_different_titles(self):
        a = dedupe.fingerprint("school fees statement")
        b = dedupe.fingerprint("how to prepare a school fees statement kenya")
        self.assertGreaterEqual(dedupe.similarity(a, b), 0.55)
        self.assertTrue(dedupe.is_duplicate(a, [b]))

    def test_different_intent_not_dup(self):
        a = dedupe.fingerprint("school fees statement template")
        b = dedupe.fingerprint("school fees arrears meaning")
        self.assertFalse(dedupe.is_duplicate(a, [b], threshold=0.7))

    def test_intent_markers_change_signature(self):
        a = dedupe.fingerprint("fee statement template")
        b = dedupe.fingerprint("fee statement")
        # template marker tilts toward different intent → similarity drops
        self.assertLess(dedupe.similarity(a, b), 0.8)


class TestClassifyIntent(unittest.TestCase):
    def test_commercial(self):
        self.assertEqual(dedupe.classify_intent(
            "mwalimu ease vs zeraki pricing"), "commercial")

    def test_transactional(self):
        self.assertEqual(dedupe.classify_intent(
            "school fees calculator kenya"), "transactional")

    def test_navigational(self):
        self.assertEqual(dedupe.classify_intent(
            "mwalimu pro login portal"), "navigational")

    def test_informational(self):
        self.assertEqual(dedupe.classify_intent(
            "how to manage school fees records"), "informational")


class TestWorkType(unittest.TestCase):
    def test_tool(self):
        self.assertEqual(dedupe.detect_work_type("merit list generator"),
                         "tool")

    def test_resource(self):
        self.assertEqual(dedupe.detect_work_type("admission form template"),
                         "resource")

    def test_commercial(self):
        self.assertEqual(dedupe.detect_work_type("zeraki alternative"),
                         "commercial")

    def test_article(self):
        self.assertEqual(dedupe.detect_work_type(
            "how to run a school election"), "article")


class TestSlugifyKey(unittest.TestCase):
    def test_key(self):
        self.assertEqual(dedupe.slugify_key("School Fees! Calculator?"),
                         "school-fees-calculator")

    def test_len_cap(self):
        self.assertLessEqual(len(dedupe.slugify_key("x " * 200)), 140)


if __name__ == "__main__":
    unittest.main()
