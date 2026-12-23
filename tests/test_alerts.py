import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import alert_news
from alert_news import format_alert, merge_articles


def art(title, source="Reuters", topic="Iran"):
    return {"topic_name": topic, "title": title, "source": source, "link": "https://x.example/" + title[:9]}


A = "Iran says third oil tanker caught fire near Hormuz"
B = "Tehran vows painful revenge after deadly drone strike"
C = "Iran promises to retaliate for Iraq attack"


def merge(articles, recent=(), reply=None):
    side = reply if isinstance(reply, Exception) else None
    with mock.patch.object(alert_news, "create", return_value=reply, side_effect=side), \
            mock.patch.object(alert_news, "get_llm"):
        return merge_articles(articles, [{"title": t} for t in recent], {})


class Merge(unittest.TestCase):
    def test_fallback_merges_locally_in_english(self):
        for reply in (RuntimeError("down"), "not json", "[1, 2]"):
            out = merge([art(A + " - Reuters"), art(A + " - AP News", "AP"), art(B)], reply=reply)
            self.assertEqual([(a["title"], a["others"]) for a in out], [(A, 1), (B, 0)])

    def test_new_figures_are_not_a_repeat(self):
        old = "Death toll from Serbia factory blast rises to 20 people"
        self.assertEqual(len(merge([art(old.replace("20", "25"))], [old], RuntimeError("x"))), 1)
        self.assertEqual(len(merge([art(old)], [old], RuntimeError("x"))), 0)

    def test_llm_titles_and_groups(self):
        reply = json.dumps([{"id": 1, "zh": "油轮起火", "same_as": None},
                            {"id": 2, "zh": "伊朗誓言报复", "same_as": None},
                            {"id": 3, "zh": "伊朗承诺报复", "same_as": 2}])
        out = merge([art(A), art(B), art(C, "AP")], reply="```json\n" + reply + "\n```")
        self.assertEqual([(a["title"], a["others"]) for a in out], [("油轮起火", 0), ("伊朗誓言报复", 1)])

    def test_llm_repeat_of_sent_event_and_bad_refs(self):
        reply = json.dumps([{"id": 1, "zh": "报复", "same_as": "s1"},
                            {"id": 2, "zh": "", "same_as": 2},
                            {"id": 3, "zh": "三", "same_as": "s99"}])
        out = merge([art(C), art(A), art("Oil jumps five percent in Asia trade")], [B], reply)
        self.assertEqual([a["title"] for a in out], [A, "三"])

    def test_format(self):
        line = format_alert({**art("A & B"), "others": 2})
        self.assertIn(">A &amp; B</a> · Reuters +2", line)


class Run(unittest.TestCase):
    """run() against a temporary state directory."""

    def poll(self, state, titles, send):
        settings = {"alert_state_path": os.path.join(state, "seen_urls.json")}
        found = {a["link"]: a for a in map(art, titles)}
        with mock.patch.object(alert_news, "load_config", return_value=([], [], settings)), \
                mock.patch.object(alert_news, "_load_dotenv"), \
                mock.patch.object(alert_news, "collect_candidates", return_value=found), \
                mock.patch.object(alert_news, "create", side_effect=RuntimeError("down")), \
                mock.patch.object(alert_news, "get_llm"), \
                mock.patch.object(alert_news, "send_telegram", send):
            return alert_news.run(rednote=False)

    def test_failed_send_is_retried_and_repeats_are_silent(self):
        with tempfile.TemporaryDirectory() as state:
            self.assertEqual(self.poll(state, [A], mock.Mock(side_effect=OSError("x"))), 1)
            send = mock.Mock()
            self.assertEqual(self.poll(state, [A], send), 0)
            send.assert_called_once()
            again = mock.Mock()
            self.poll(state, ["BREAKING: " + A], again)  # other URL, same event
            again.assert_not_called()
            with open(os.path.join(state, "seen_urls.json")) as f:
                self.assertEqual(len(json.load(f)), 2)


if __name__ == "__main__":
    unittest.main()
