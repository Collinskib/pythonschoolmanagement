import unittest

from content_engine import quality

GOOD = """
<p>A fee statement is the document parents actually read.</p>
<img src="x.jpg" alt="A school fee statement showing itemised balances">
<h2>What a statement must show</h2>
<p>Every statement needs the opening balance...</p>
<h2>Step by step</h2>
<ol><li>Pull the ledger</li><li>Compute arrears</li></ol>
<h2>Common mistakes</h2>
<p>Many bursars forget the waiver line.""" + (" More detail on Kenyan "
                                             "school fee practice and "
                                             "recording rules." * 90) + """
<h2>FAQ</h2>
<p>How often? Every term.</p>
<p>Mwalimu Ease automates this — <a href="/news/x/">see fee records</a>.
<a href="/pricing/">pricing</a> <a href="/tools/">tools</a>
<a href="/news/y/">another post</a></p>
<h2>Sources</h2><p>Kenya MoE guidelines.</p>
"""

BAD = """
<p>Short intro. In today's fast-paced world, schools need software.</p>
<p>According to a recent study, 80% of schools lose money. In conclusion,
buy now. It is important to note this changes everything.</p>
"""


class TestQuality(unittest.TestCase):
    def test_good_article_passes(self):
        r = quality.check_article(GOOD, {"primary_keyword": "fee statement"})
        fails = [c for c in r["checks"]
                 if not c["ok"] and c["severity"] == "block"]
        self.assertEqual(fails, [], r["checks"])
        self.assertTrue(r["passed"])

    def test_bad_article_blocked(self):
        r = quality.check_article(BAD)
        self.assertFalse(r["passed"])
        ids = {c["id"] for c in r["checks"]
               if not c["ok"] and c["severity"] == "block"}
        self.assertIn("length", ids)
        self.assertIn("banned-phrases", ids)
        self.assertIn("fabrication-risk", ids)
        self.assertIn("image-present", ids)
        self.assertIn("internal-links", ids)
        self.assertIn("cta", ids)

    def test_missing_alt_blocked(self):
        html = GOOD.replace('alt="A school fee statement', 'alt=""')
        r = quality.check_article(html)
        self.assertFalse(r["passed"])

    def test_h1_in_body_blocked(self):
        r = quality.check_article(GOOD + "<h1>Oops</h1>")
        self.assertFalse(r["passed"])

    def test_report_renders(self):
        self.assertIn("PUBLISHABLE" if True else "", 
                      quality.render_report(
                          quality.check_article(GOOD)))


if __name__ == "__main__":
    unittest.main()
