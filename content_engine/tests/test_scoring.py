import datetime
import unittest

from content_engine import scoring


def opp(**kw):
    base = {"topic": "school fees calculator kenya",
            "primary_keyword": "school fees calculator",
            "related_keywords": [], "search_intent": "transactional",
            "target_audience": "bursars",
            "evidence": {}, "competitor_urls": [], "pillar": "fees",
            "work_type": "tool", "product_feature": "fees",
            "authoritative_sources": []}
    base.update(kw)
    return base


class TestScoring(unittest.TestCase):
    def test_measured_demand_beats_unknown(self):
        strong = scoring.score(opp(evidence={
            "gsc_impressions": 500, "clicks": 5, "position": 8,
            "own_pages": []}))
        weak = scoring.score(opp(evidence={"suggested": True}))
        self.assertGreater(strong["priority_score"], weak["priority_score"])

    def test_striking_distance_scores_high(self):
        o = scoring.score(opp(evidence={
            "gsc_impressions": 100, "position": 8,
            "own_pages": ["https://mwalimuease.com/news/x/"]}))
        self.assertEqual(o["scores"]["gsc_evidence"]["score"], 13)

    def test_owned_query_scores_low(self):
        o = scoring.score(opp(evidence={
            "gsc_impressions": 100, "position": 1.5,
            "own_pages": ["https://mwalimuease.com/news/x/"]}))
        self.assertEqual(o["scores"]["gsc_evidence"]["score"], 2)

    def test_never_invent_demand(self):
        o = scoring.score(opp(evidence={}))
        self.assertIsNone(o["evidence"].get("gsc_impressions"))
        self.assertEqual(o["scores"]["search_demand"]["score"], 1)

    def test_commercial_beats_navigational(self):
        c = scoring.score(opp(search_intent="commercial",
                              topic="best school management software kenya",
                              primary_keyword="school management software"))
        n = scoring.score(opp(search_intent="navigational",
                              topic="mwalimu login",
                              primary_keyword="mwalimu login"))
        self.assertGreater(c["priority_score"], n["priority_score"])

    def test_tool_bonus(self):
        t = scoring.score(opp(work_type="tool"))
        a = scoring.score(opp(work_type="article",
                              topic="how to manage fees"))
        self.assertGreaterEqual(
            t["scores"]["original_value"]["score"],
            a["scores"]["original_value"]["score"])

    def test_seasonal_boost(self):
        today = datetime.date(2026, 1, 15)  # admissions window
        o = scoring.score(opp(topic="school admission form kenya",
                              primary_keyword="school admission form",
                              related_keywords=["admissions"]),
                          today=today)
        self.assertIn("seasonal_boost", o["scores"])

    def test_sort_order(self):
        opps = scoring.score_all([
            opp(topic="mwalimu login", evidence={"suggested": True}),
            opp(topic="fee statement kenya",
                evidence={"gsc_impressions": 120, "position": 6,
                          "own_pages": []})])
        self.assertEqual(opps[0]["topic"], "fee statement kenya")


if __name__ == "__main__":
    unittest.main()
