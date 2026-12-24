import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import alert_news
import feed
import rednote_digest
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

    def poll(self, state, titles, send, feed_dir=None):
        settings = {"alert_state_path": os.path.join(state, "seen_urls.json")}
        found = {a["link"]: a for a in map(art, titles)}
        with mock.patch.object(alert_news, "load_config", return_value=([], [], settings)), \
                mock.patch.object(alert_news, "_load_dotenv"), \
                mock.patch.object(alert_news, "collect_candidates", return_value=found), \
                mock.patch.object(alert_news, "create", side_effect=RuntimeError("down")), \
                mock.patch.object(alert_news, "get_llm"), \
                mock.patch.object(feed, "FEED_DIR", feed_dir or os.path.join(state, "feed")), \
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

    def test_feed_gets_what_was_sent(self):
        with tempfile.TemporaryDirectory() as state:
            path = os.path.join(state, "feed", "headlines.jsonl")
            self.poll(state, [A], mock.Mock(side_effect=OSError("x")))
            self.assertFalse(os.path.exists(path))
            self.poll(state, [A], mock.Mock())
            self.poll(state, ["BREAKING: " + A], mock.Mock())
            with open(path, encoding="utf-8") as f:
                rows = [json.loads(line) for line in f]
            self.assertEqual(len(rows), 1)
            self.assertEqual((rows[0]["title_en"], rows[0]["url"], rows[0]["source"]),
                             (A, art(A)["link"], "Reuters"))
            self.assertTrue(rows[0]["id"] and rows[0]["ts"] and rows[0]["topic"])

    def test_broken_feed_does_not_stop_alerts(self):
        with tempfile.TemporaryDirectory() as state:
            send = mock.Mock()
            self.assertEqual(self.poll(state, [A], send, feed_dir="/dev/null/feed"), 0)
            send.assert_called_once()
            self.assertEqual(self.poll(state, [A], again := mock.Mock()), 0)  # marked seen
            again.assert_not_called()


class RednoteFeed(unittest.TestCase):
    def test_saved_only_on_commit(self):
        note = {"id": "n1", "token": "t=1", "title": "", "desc": "正文", "author": "作者", "time": 1766400000000}
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {**rednote_digest.DEFAULTS, "state_path": os.path.join(tmp, "seen.json")}
            with mock.patch.object(feed, "FEED_DIR", os.path.join(tmp, "feed")), \
                    mock.patch.object(rednote_digest, "_load_dotenv"), \
                    mock.patch.object(rednote_digest, "load_settings", return_value=({}, cfg)), \
                    mock.patch.object(rednote_digest, "state_dir_for", return_value=tmp), \
                    mock.patch.object(rednote_digest, "fetch_notes", return_value=([note], [note])), \
                    mock.patch.object(rednote_digest, "pick_significant", return_value=[(note, "摘要")]):
                items, commit = rednote_digest.collect()
                path = os.path.join(tmp, "feed", "rednote.jsonl")
                self.assertFalse(os.path.exists(path))
                commit()
            with open(path, encoding="utf-8") as f:
                row = json.loads(f.read())
        self.assertEqual((row["id"], row["title"], row["body"], row["author"]), ("rednote-n1", "正文", "摘要", "作者"))
        self.assertEqual(row["posted"], "2025-12-22T10:40:00+00:00")
        self.assertIn("/item/n1?xsec_token=t%3D1&xsec_source=pc_feed", row["url"])
        self.assertIn("&amp;xsec_source=pc_feed\">正文</a> · 作者", items[0])  # the message is unchanged


if __name__ == "__main__":
    unittest.main()
