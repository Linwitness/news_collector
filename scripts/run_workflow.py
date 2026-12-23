"""
run_workflow.py — Main orchestrator for the news collector pipeline.

Run manually:
    python3 scripts/run_workflow.py
    python3 scripts/run_workflow.py --force         # redo topics that already have a report today
    python3 scripts/run_workflow.py --weekly-only   # just the weekly summary + its digest

Or on a schedule via scripts/run_cron.sh (see README "Scheduling").
"""

import json
import os
import sys
import time
from datetime import datetime

# Ensure the project root is on sys.path so sibling scripts are importable
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE_DIR, "scripts"))


def _load_dotenv(base_dir: str) -> None:
    """Load .env file into os.environ without overriding existing vars."""
    env_path = os.path.join(base_dir, ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            os.environ.setdefault(key.strip(), val.strip())

_load_dotenv(BASE_DIR)

from fetch_news import fetch_all
from analyze_news import analyze_topic, load_questions, load_standing_questions, previous_context
from weekly_summary import generate_weekly


QUESTIONS_TEMPLATE = """# User Questions
<!-- Add your one-off questions below. They will be answered in the next run and then cleared. -->

"""


def load_settings(base_dir: str) -> dict:
    with open(os.path.join(base_dir, "config", "settings.json")) as f:
        return json.load(f)


def load_topics(base_dir: str) -> list[dict]:
    with open(os.path.join(base_dir, "config", "topics.json")) as f:
        return json.load(f)


def clear_questions(questions_path: str) -> None:
    with open(questions_path, "w") as f:
        f.write(QUESTIONS_TEMPLATE)


def is_friday() -> bool:
    return datetime.now().weekday() == 4  # Monday=0, Friday=4


def run_weekly(settings: dict, topics: list[dict], date_str: str) -> None:
    """Write the weekly summary and send its Telegram digest."""
    try:
        weekly_reports = generate_weekly(BASE_DIR, topics, settings)
        if weekly_reports:
            try:
                from notify import build_weekly_digest, send_telegram
                weekly_digest = build_weekly_digest(date_str, weekly_reports)
                send_telegram(weekly_digest, BASE_DIR, html_mode=True, preview=False,
                              channel="news")
                print("  Weekly Telegram digest sent.")
            except Exception as e:
                print(f"  WARNING: weekly Telegram digest failed: {e}")
    except Exception as e:
        print(f"  ERROR generating weekly summary: {e}")


def main():
    if "--weekly-only" in sys.argv:
        # Catch-up path (run_cron.sh): today's dailies exist but the weekly doesn't.
        print(f"\n{'='*60}")
        print(f"Weekly summary only — {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        print(f"{'='*60}\n")
        run_weekly(load_settings(BASE_DIR), load_topics(BASE_DIR),
                   datetime.now().strftime("%B %d, %Y"))
        print(f"\n{'='*60}\nDone.\n{'='*60}\n")
        return

    print(f"\n{'='*60}")
    print(f"News Collector — {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"{'='*60}\n")

    settings = load_settings(BASE_DIR)
    topics = load_topics(BASE_DIR)

    output_dir = os.path.join(BASE_DIR, settings["output_dir"], "daily")
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(os.path.join(BASE_DIR, "logs"), exist_ok=True)

    questions_path = os.path.join(BASE_DIR, "questions.md")
    default_questions_path = os.path.join(BASE_DIR, "config", "default_questions.md")

    date_str = datetime.now().strftime("%B %d, %Y")
    date_tag = datetime.now().strftime("%Y%m%d")
    force = "--force" in sys.argv

    def report_path(topic: dict) -> str:
        return os.path.join(output_dir, f"{topic['id']}_{date_tag}.md")

    # A retry slot redoes only the topics that failed, so nothing is sent twice.
    pending = [t for t in topics if force or not os.path.exists(report_path(t))]
    if not pending:
        print("All topics already have today's report (use --force to redo them).")
        return

    # 1. Fetch news
    print("Step 1: Fetching news from RSS feeds …")
    articles_by_topic = fetch_all(BASE_DIR)

    # 2. Load questions
    user_questions = load_questions(questions_path)

    if user_questions:
        print(f"\nOne-off questions found:\n{user_questions}\n")
    else:
        print("\nNo one-off questions today.\n")

    # 3. Analyze each topic and write daily MD
    print("Step 2: Analyzing topics with Claude …")
    reports = []
    written_urls = []
    for topic in pending:
        tid = topic["id"]
        articles = articles_by_topic.get(tid, [])
        standing_questions = load_standing_questions(default_questions_path, tid)
        print(f"\n  Topic: {topic['name']} ({len(articles)} articles)")

        # Retry on transient failures (e.g. network blips) so a single error
        # doesn't silently drop a whole topic for the day.
        md_content = None
        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            try:
                md_content = analyze_topic(
                    topic=topic,
                    articles=articles,
                    standing_questions=standing_questions,
                    user_questions=user_questions,
                    settings=settings,
                    date_str=date_str,
                    previous=previous_context(output_dir, tid, date_tag),
                )
                break
            except Exception as e:
                if attempt < max_attempts:
                    delay = 20 * attempt  # 20s, 40s
                    print(f"  WARNING: analyzing '{topic['name']}' failed "
                          f"(attempt {attempt}/{max_attempts}): {e} — retrying in {delay}s")
                    time.sleep(delay)
                else:
                    print(f"  ERROR analyzing topic '{topic['name']}' "
                          f"after {max_attempts} attempts: {e}")
        if md_content is None:
            continue

        out_path = report_path(topic)
        with open(out_path, "w") as f:
            f.write(md_content)
        print(f"  Written: {out_path}")
        reports.append((topic["name"], len(articles), md_content))
        written_urls += [art["link"] for art in articles if art.get("link")]

    # Step 2a. Mark processed URLs as seen so the alert poller skips them.
    try:
        from alert_news import mark_urls_seen
        mark_urls_seen(written_urls, settings)
    except Exception as e:
        print(f"  WARNING: could not update seen-state: {e}")

    # Step 2b. Send Telegram digest
    print("\nStep 2b: Sending Telegram digest …")
    try:
        if reports:
            from notify import build_digest, send_telegram
            send_telegram(build_digest(date_str, reports), BASE_DIR, html_mode=True,
                          preview=False, channel="news")
            print("  Telegram notification sent.")
        else:
            print("  No report was written; nothing to send.")
    except Exception as e:
        print(f"  WARNING: Telegram notification failed: {e}")

    # 4. Clear one-off questions, once every topic has answered them
    failed = [t["name"] for t in topics if not os.path.exists(report_path(t))]
    if user_questions and failed:
        print(f"\nStep 3: Keeping questions.md for the retry of: {', '.join(failed)}")
    elif user_questions:
        print("\nStep 3: Clearing answered questions …")
        clear_questions(questions_path)
        print("  questions.md reset to empty template.")
    else:
        print("\nStep 3: No questions to clear.")

    # 5. Weekly summary (Fridays only)
    weekly_path = os.path.join(BASE_DIR, settings["output_dir"], "weekly",
                               f"weekly_summary_{date_tag}.md")
    if is_friday() and os.path.exists(weekly_path) and not force:
        print("\nStep 4: This week's summary is already done.")
    elif is_friday():
        print("\nStep 4: Today is Friday — generating weekly summary …")
        run_weekly(settings, topics, date_str)
    else:
        day_name = datetime.now().strftime("%A")
        print(f"\nStep 4: Skipping weekly summary (today is {day_name}, not Friday).")

    print(f"\n{'='*60}")
    print("Done.")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    main()
