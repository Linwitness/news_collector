import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from fetch_news import rank_articles, score_article
from textmatch import same_work, title_words


def article(title, summary="", published="2026-12-22 10:00 UTC", link=None):
    return {"title": title, "summary": summary, "published": published, "link": link or title}


class ScoreArticle(unittest.TestCase):
    def test_no_match_inside_words(self):
        self.assertEqual(score_article("Thousands cheer at Stonehenge", ["USA"]), 0)
        self.assertEqual(score_article("Federal judge accused; a stocking", ["Fed", "stock"]), 0)

    def test_alternatives_count_once(self):
        self.assertEqual(score_article("Iranian drones over Iran", ["Iran|Iranian"]), 1)
        self.assertEqual(score_article("Iranians shiver", ["Iran|Iranian"]), 1)

    def test_whole_words_plurals_and_punctuation(self):
        self.assertEqual(score_article("US-Iran talks: S&P 500 up, tariffs down",
                                       ["Iran", "US-Iran", "S&P 500", "tariff"]), 4)


class RankArticles(unittest.TestCase):
    topic = {"keywords": ["Iran", "Hormuz"]}

    def test_title_beats_summary_then_newest(self):
        arts = [article("Oil prices climb again today", "Iran fears"),
                article("Older strike on Iran port", published="2026-12-22 01:00 UTC"),
                article("Newer protest in Iran capital", published="2026-12-22 09:00 UTC"),
                article("Undated story concerning Iran", published="unknown")]
        got = [a["title"].split()[0] for a in rank_articles(arts, self.topic, 10)]
        self.assertEqual(got, ["Newer", "Older", "Undated", "Oil"])

    def test_drops_near_identical_titles_and_non_matches(self):
        arts = [article("Iran says third oil tanker caught fire near Hormuz - Reuters", link="a"),
                article("Iran says third oil tanker caught fire near Hormuz - AP News", link="b"),
                article("Dumplings at winter solstice", link="c")]
        self.assertEqual(len(rank_articles(arts, self.topic, 10)), 1)


class Titles(unittest.TestCase):
    def test_same_work(self):
        self.assertFalse(same_work(title_words("Iran strikes"), title_words("Iran strikes")))  # too short


if __name__ == "__main__":
    unittest.main()
