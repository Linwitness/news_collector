import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import analyze_news
from analyze_news import check_daily, check_translation, previous_context
from links import LinkRefs
from llm import response_text
from notify import _visible_len, build_digest

EN = """# T: Daily News Summary — December 22, 2026

## What Changed Since Yesterday
- Strike in **Iraq** ([BBC](https://b.example/1))
- Second

---

## Standing Questions Analysis
**Q: Why?**
Because.

## User Q&A
*No questions submitted for today.*

## Top News (Last 24 Hours)

### 1. First & story
Something happened. More text.
**Source:** [Reuters](https://r.example/1?a=1&b=2) | Published: now

### 2. Second story
Another thing.
**Source:** [AP](https://a.example/2) | Published: now

## Analysis
Text.

## Trend Prediction
**Short-term:**
- Oil rises. Then falls.

## Leave Your Questions for Tomorrow
> edit
"""
ZH = (EN.replace("What Changed Since Yesterday", "今日变化").replace("Strike in **Iraq**", "**伊拉克**遭袭")
      .replace("First & story", "第一条 & 新闻").replace("Something happened. More", "事情发生了。更多")
      .replace("Top News (Last 24 Hours)", "过去24小时要闻").replace("Oil rises. Then falls.", "油价上涨。随后回落。")
      .replace("Trend Prediction", "趋势"))
REFUSAL = "I can't produce this report as requested.\n\n## Why I can't write this report\n\nFictional."


class Links(unittest.TestCase):
    def test_round_trip(self):
        refs = LinkRefs()
        short = refs.shorten("[A](https://x.example/1) [B](https://x.example/2) [C](https://x.example/1)")
        self.assertEqual(short, "[A](ref:1) [B](ref:2) [C](ref:1)")
        self.assertEqual(refs.expand(short),
                         "[A](https://x.example/1) [B](https://x.example/2) [C](https://x.example/1)")

    def test_unknown_and_odd_forms(self):
        refs = LinkRefs()
        refs.add("https://x.example/1")
        refs.add("https://x.example/2")
        self.assertEqual(refs.expand("[A](ref:9) [B](https://made.up/)"), "A B")
        self.assertEqual(refs.expand("[A](ref:1, ref:2)"),
                         "[A](https://x.example/1), [A](https://x.example/2)")
        self.assertEqual(refs.expand("text (ref:2)"), "text ([link](https://x.example/2))")
        self.assertEqual(refs.expand("[A](https://x.example/1)"), "[A](https://x.example/1)")


class CheckDaily(unittest.TestCase):
    def test_good(self):
        self.assertEqual(check_daily("preamble\n---\n" + EN, 5), EN.strip())

    def test_refusal_cutoff_and_no_stories(self):
        with self.assertRaises(ValueError):
            check_daily(REFUSAL, 5)
        with self.assertRaises(ValueError):
            check_daily(EN[:EN.index("### 2.")], 5)
        no_stories = EN.replace("### ", "")
        with self.assertRaises(ValueError):
            check_daily(no_stories, 5)
        check_daily(no_stories, 0)

    def test_translation(self):
        check_translation(EN, ZH)
        for bad in (EN, ZH[:ZH.index("### 2.")]):
            with self.assertRaises(ValueError):
                check_translation(EN, bad)

    def test_bad_translation_is_retried_alone(self):
        with mock.patch.object(analyze_news, "create", side_effect=[EN, ZH[:200], ZH]) as create, \
                mock.patch.object(analyze_news, "get_llm", return_value=mock.MagicMock()):
            out = analyze_news.analyze_topic({"id": "t", "name": "T"}, [], "", "", {}, "d")
        self.assertEqual(create.call_count, 3)
        self.assertIn("第一条", out)


class PreviousContext(unittest.TestCase):
    def test_skips_broken_today_and_old(self):
        with tempfile.TemporaryDirectory() as d:
            def write(tag, text):
                with open(os.path.join(d, f"t_{tag}.md"), "w") as f:
                    f.write(text)
            write("20261222", EN)
            write("20261221", REFUSAL)
            self.assertEqual(previous_context(d, "t", "20261222"), "")
            write("20261218", EN)
            self.assertEqual(previous_context(d, "t", "20261222"), "")
            write("20261220", EN + "\n---\n---\n" + ZH)
            got = previous_context(d, "t", "20261222")
            self.assertIn("20261220", got)
            self.assertIn("First & story", got)
            self.assertNotIn("https://", got)
            self.assertNotIn("第一条", got)


class Digest(unittest.TestCase):
    def test_linked_html(self):
        out = build_digest("December 22, 2026", [("T", 40, EN + "\n---\n---\n" + ZH)])
        self.assertIn("🆕 今日变化", out)
        self.assertIn('- <b>伊拉克</b>遭袭 (<a href="https://b.example/1">BBC</a>)', out)
        self.assertIn('1. <a href="https://r.example/1?a=1&amp;b=2">第一条 &amp; 新闻</a>', out)
        self.assertIn("事情发生了。", out)
        self.assertNotIn("更多", out)
        self.assertIn("📈 展望: 油价上涨。", out)
        self.assertLess(_visible_len(out), 4000)


class ResponseText(unittest.TestCase):
    def test_stop_reason(self):
        def msg(stop):
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="hi")], stop_reason=stop,
                                   usage=SimpleNamespace(output_tokens=1))
        self.assertEqual(response_text(msg("end_turn")), "hi")
        for stop in (None, "refusal"):
            with self.assertRaises(RuntimeError):
                response_text(msg(stop))


if __name__ == "__main__":
    unittest.main()
