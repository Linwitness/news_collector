"""
notify.py — Build a short news digest and send it via Telegram.

No third-party packages required (uses urllib.request from stdlib).
"""

import html
import os
import re
import urllib.error
import urllib.request
import urllib.parse
import json


def _get_chinese_section(md_content: str) -> str:
    """Return the Chinese half of a bilingual report."""
    marker = "\n---\n---\n"
    idx = md_content.find(marker)
    if idx == -1:
        return md_content
    return md_content[idx + len(marker):]


def build_digest(date_str: str, topic_reports: list[tuple]) -> str:
    """
    Build the Chinese daily digest as Telegram HTML (send with html_mode=True): per
    topic, what changed since yesterday, the top stories (each title links to its
    article) and the first prediction.

    The sections are located by their names in the English half and read at the same
    position in the Chinese one; analyze_news.check_translation guarantees that both
    halves have the same sections and stories.

    Args:
        date_str: Human-readable date, e.g. "March 15, 2026"
        topic_reports: List of (topic_name, article_count, md_content) tuples
    """
    lines = [f"\U0001f4f0 每日新闻摘要 · {html.escape(date_str)}", ""]

    for topic_name, article_count, md_content in topic_reports:
        chinese = _get_chinese_section(md_content)
        en_sections = _split_h2_sections(md_content[: len(md_content) - len(chinese)])
        zh_sections = _split_h2_sections(chinese)

        def section(name):
            """(English body, Chinese body) of a section, "" when missing."""
            for (header, body), (_, zh_body) in zip(en_sections, zh_sections):
                if header.startswith(name):
                    return body, zh_body
            return "", ""

        lines.append(f"<b>【{html.escape(topic_name)}】</b>({article_count} 篇)")

        changes = [ln.strip() for ln in section("What Changed")[1].splitlines()
                   if re.match(r"\s*[-*•]\s", ln)]
        if changes:
            lines.append("🆕 今日变化")
            lines += ["- " + _md_to_html(re.sub(r"^[-*•]\s+", "", ln)) for ln in changes[:4]]

        en_news, zh_news = section("Top News")
        urls = [link.group(2) if link else "" for link in
                (_MD_LINK.search(block) for block in re.split(r"(?m)^###\s+", en_news)[1:])]
        for i, (title, summary) in enumerate(_top_stories(zh_news, n=5), 1):
            title = html.escape(title)
            if i <= len(urls) and urls[i - 1]:
                title = f'<a href="{html.escape(urls[i - 1])}">{title}</a>'
            lines.append(f"{i}. {title}")
            if summary:
                lines.append(f"   {html.escape(summary)}")

        trend = _first_prediction(section("Trend Prediction")[1])
        if trend:
            lines.append(f"📈 展望: {html.escape(trend)}")
        lines.append("")

    return "\n".join(lines).strip()


def _split_h2_sections(md_content: str) -> list[tuple[str, str]]:
    """Split a markdown report into (header_text, body) pairs by H2 (`## `) headers.

    Order is preserved. The H1 title and any preamble before the first H2 are
    dropped (only `## ` sections are returned).
    """
    sections = []
    parts = re.split(r"(?m)^##\s+(?!#)(.+)$", md_content)
    # parts = [preamble, header1, body1, header2, body2, ...]
    for i in range(1, len(parts), 2):
        header = parts[i].strip()
        body = parts[i + 1].strip() if i + 1 < len(parts) else ""
        sections.append((header, body))
    return sections


def _trim_lines(text: str, max_lines: int) -> str:
    """Keep at most `max_lines` non-empty lines of `text`, joined by newlines."""
    kept = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    return "\n".join(kept[:max_lines])


def build_weekly_digest(date_str: str, weekly_reports: list[tuple]) -> str:
    """
    Build a concise Chinese weekly digest for Telegram, as Telegram HTML: each
    source link is hidden under its name (send with html_mode=True).

    For each topic we surface three sections by H2 *position* (robust to how the
    translator renders the header text). The weekly template emits H2 sections in
    a fixed order:
        0: Key Events This Week
        1: How This Week Compares to Last Week
        2: Evolving Trends
        3: Updated Trend Predictions
        4: Sources Referenced This Week

    Args:
        date_str: Human-readable date, e.g. "June 19, 2026"
        weekly_reports: List of (topic_name, english_report, chinese_report) tuples.

    Returns:
        Formatted digest string.
    """
    lines = [f"\U0001f4c5 每周新闻综述 · {html.escape(date_str)}", ""]

    for topic_name, _english, chinese in weekly_reports:
        sections = _split_h2_sections(chinese)
        lines.append(f"<b>【{html.escape(topic_name)}】</b>")

        # (section position, lines kept): 0 Key Events, 1 Comparison to last week,
        # 3 Updated trend predictions.
        for pos, max_lines in ((0, 5), (1, 4), (3, 5)):
            if len(sections) > pos:
                header, body = sections[pos]
                lines.append(f"■ {html.escape(header)}")
                lines.append(_md_to_html(_trim_lines(body, max_lines)))

        lines.append("")

    return "\n".join(lines).strip()


_MD_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_HTML_MD_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
_HTML_BOLD = re.compile(r"\*\*(.+?)\*\*")  # may hold an italic: **就业*流失*：…**
# No word-boundary check: \w matches Chinese characters, and *x* works mid-word in markdown.
_HTML_ITALIC = re.compile(r"(?<!\*)\*(?![\s*])([^*\n]+?)(?<![\s*])\*(?!\*)")
_HTML_TAG = re.compile(r"<(/?)([abi])\b[^>]*>")


def _tags_balanced(line: str) -> bool:
    stack = []
    for m in _HTML_TAG.finditer(line):
        if not m.group(1):
            stack.append(m.group(2))
        elif not stack or stack.pop() != m.group(2):
            return False
    return not stack


def _md_to_html(text: str) -> str:
    """Report markdown to Telegram HTML: [text](url) becomes a link hidden under its
    text, **x** bold and *x* italic. Everything else is escaped. Pairs are matched
    within a line; a line whose bold/italic would cross a link keeps only its links,
    so Telegram never gets unbalanced tags."""
    out = []
    for line in html.escape(text).split("\n"):  # escape also makes & in URLs &amp;
        linked = _HTML_MD_LINK.sub(r'<a href="\2">\1</a>', line)
        styled = _HTML_ITALIC.sub(r"<i>\1</i>", _HTML_BOLD.sub(r"<b>\1</b>", linked))
        out.append(styled if _tags_balanced(styled) else linked)
    return "\n".join(out)


def _plain(text: str) -> str:
    """Markdown to plain text: links become their text, bold/italic markers go."""
    return _MD_LINK.sub(r"\1", text).replace("**", "").replace("*", "").strip()


def _first_sentence(line: str, limit: int = 150) -> str:
    end = re.search(r"[。！？]|[.!?](?=\s|$)", line)
    return line[: end.end()] if end else line[:limit]


def _bullet_groups(body: str) -> list[tuple[str, list[str]]]:
    """(label, bullets) for a section made of `**Label**` lines, each followed by
    bullets, as plain text. Bullets before any label get the label ""; a line that
    is neither a label nor a bullet continues the bullet above it."""
    groups = [("", [])]
    for raw in body.splitlines():
        line = raw.strip()
        if not line:
            continue
        label = re.fullmatch(r"\*\*(.+?)\*\*\s*[:：]?", line)
        if label:
            groups.append((label.group(1).strip().rstrip(":："), []))
        elif re.match(r"[-•*]\s", line) or not groups[-1][1]:
            groups[-1][1].append(_plain(line.lstrip("-•*").strip()))
        else:
            groups[-1][1][-1] += " " + _plain(line)
    return [(label, bullets) for label, bullets in groups if bullets]


def _highlight_items(body: str) -> list[tuple[str, str, str]]:
    """(title, summary, url) for each `### N. [Title](URL)` item of a Highlights
    section. The title prefers the translator's Chinese rendering in
    parentheses after the link; the summary is the text below the author line."""
    items = []
    for block in re.split(r"(?m)^###\s+", body)[1:]:
        lines = block.strip().splitlines()
        link = _MD_LINK.search(lines[0])
        if not link:
            continue
        rest = lines[0][link.end():].strip()
        zh_title = re.match(r"^[（(](.+)[)）]$", rest)
        title = zh_title.group(1) if zh_title else link.group(1)
        text = [ln for ln in lines[1:] if ln.strip() and not ln.strip().startswith("*")]
        items.append((title, _plain(" ".join(text)), link.group(2)))
    return items


def build_papers_digest(date_str: str, paper_reports: list[tuple]) -> str:
    """
    Build the Chinese Telegram digest of a paper report (Mon/Wed/Sat), as Telegram
    HTML (send with html_mode=True): for each topic, every Highlights paper's title,
    which is the link to the paper, and its summary, then the gaps & implications.
    Those are capped so the paper summaries make up at least 3/4 of the text.

    The paper template emits H2 sections in a fixed order (found by position,
    so translated headers don't matter):
        0: Highlights  1: Paper Digest  2: Research Trends & Analysis
        3: Gaps & Implications

    Args:
        paper_reports: List of (topic_name, item_count, english_report, chinese_report).
    """
    lines = [f"\U0001f4da 论文速递 · {html.escape(date_str)}", ""]

    for topic_name, count, english, chinese in paper_reports:
        sections = _split_h2_sections(chinese)
        english_sections = _split_h2_sections(english)
        en_items = _highlight_items(english_sections[0][1]) if english_sections else []
        items = _highlight_items(sections[0][1]) if sections else []
        if not items:
            items = en_items  # translation lost the structure: fall back to English
        elif len(items) == len(en_items):
            # The English report's links are the checked ones (fix_links).
            items = [(t, s, en[2]) for (t, s, _), en in zip(items, en_items)]

        lines.append(f"<b>【{html.escape(topic_name)}】({count} 篇)</b>")
        summary_chars = 0
        for i, (title, summary, url) in enumerate(items, 1):
            lines.append(f'{i}. <a href="{html.escape(url)}">{html.escape(title)}</a>')
            if summary:
                lines.append(html.escape(summary))
            lines.append("")
            summary_chars += len(title) + len(summary)

        # 3: Gaps & Implications — first sentence of each bullet. The groups
        # (gaps, implications) share a budget of 1/3 of the summary text equally,
        # so summaries stay >= 3/4 of the total; each keeps at least one bullet.
        if len(sections) > 3:
            header, body = sections[3]
            groups = _bullet_groups(body)
            share = summary_chars // 3 // max(1, len(groups))
            for label, bullets in groups:
                kept = []
                for bullet in bullets:
                    sentence = _first_sentence(bullet)
                    if kept and sum(map(len, kept)) + len(sentence) > share:
                        break
                    kept.append(sentence)
                lines.append(f"🧩 {html.escape(label or header)}")
                lines += [f"- {html.escape(k)}" for k in kept]

        lines.append("")

    return "\n".join(lines).strip()


def _top_stories(body: str, n: int) -> list[tuple[str, str]]:
    """(title, first sentence) of the first n `### N. Title` stories, as plain text."""
    stories = []
    for block in re.split(r"(?m)^###\s+", body)[1: n + 1]:
        title, *rest = block.strip().splitlines()
        # The body's first line; the source line starts with a bold label (**来源：**).
        text = next((ln.strip() for ln in rest
                     if ln.strip() and not re.match(r"\*\*(来源|Source)", ln.strip())), "")
        stories.append((_plain(re.sub(r"^\d+[.、]\s*", "", title)), _first_sentence(_plain(text))))
    return stories


def _first_prediction(body: str) -> str:
    """The first sentence of the first bullet of the Trend Prediction section."""
    for _, bullets in _bullet_groups(body):
        return _first_sentence(re.sub(r"^[^\w(（\"“]+", "", bullets[0]))
    return ""


def _visible_len(text: str) -> int:
    """Length of a Telegram-HTML message as Telegram counts it: after parsing, so
    tags and hidden link URLs don't count."""
    return len(html.unescape(re.sub(r"<[^>]+>", "", text)))


def _chunk_message(text: str, limit: int = 4000, measure=len) -> list[str]:
    """
    Split `text` into chunks no larger than `limit` characters, as counted by
    `measure` (`_visible_len` for HTML messages).

    Prefers blank-line (topic) boundaries, then single newlines, and falls back
    to a hard slice for any single line longer than the limit. Links and bold
    never span lines, so only that hard slice could cut an HTML tag.
    """
    if measure(text) <= limit:
        return [text] if text else [""]

    chunks: list[str] = []
    # Split into topic blocks separated by blank lines (build_digest emits these).
    blocks = text.split("\n\n")
    current = ""

    def flush():
        nonlocal current
        if current:
            chunks.append(current.rstrip())
            current = ""

    for block in blocks:
        # If a single block is still too big, split it by lines / hard slice.
        if measure(block) > limit:
            flush()
            line_buf = ""
            for line in block.split("\n"):
                # Hard-slice an over-long line (by raw length, which is never less
                # than the measured one).
                while measure(line) > limit:
                    if line_buf:
                        chunks.append(line_buf.rstrip())
                        line_buf = ""
                    chunks.append(line[:limit])
                    line = line[limit:]
                candidate = line if not line_buf else line_buf + "\n" + line
                if measure(candidate) > limit:
                    chunks.append(line_buf.rstrip())
                    line_buf = line
                else:
                    line_buf = candidate
            if line_buf:
                chunks.append(line_buf.rstrip())
            continue

        candidate = block if not current else current + "\n\n" + block
        if measure(candidate) > limit:
            flush()
            current = block
        else:
            current = candidate

    flush()
    return [c for c in chunks if c]


def _html_to_plain(text: str) -> str:
    """Telegram-HTML message to plain text: <a href="u">t</a> -> "t u", entities unescaped."""
    text = re.sub(r'<a href="([^"]*)">(.*?)</a>',
                  lambda m: f"{m.group(2)} {m.group(1)}", text)
    return html.unescape(re.sub(r"<[^>]+>", "", text))


# Each stream can have its own bot (its own Telegram chat): None is the main bot, which sends the
# hourly alerts and the warnings; the others use TELEGRAM_BOT_TOKEN_<CHANNEL> when it is set.
TELEGRAM_CHANNELS = {None: "🔔 hourly news", "news": "📰 daily & weekly news", "papers": "📚 paper"}


def telegram_credentials(channel: str = None) -> tuple[str, str]:
    """(token, chat_id) for a channel: TELEGRAM_BOT_TOKEN_<CHANNEL> and TELEGRAM_CHAT_ID_<CHANNEL>,
    each falling back to the main bot's TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID."""
    def get(key):
        own = os.environ.get(f"{key}_{channel.upper()}", "").strip() if channel else ""
        return own or os.environ.get(key, "").strip()
    return get("TELEGRAM_BOT_TOKEN"), get("TELEGRAM_CHAT_ID")


def send_telegram(message: str, base_dir: str = None, html_mode: bool = False,
                  preview: bool = True, channel: str = None, fallback: bool = True) -> None:
    """
    Send a message via Telegram bot.

    channel picks the bot (see TELEGRAM_CHANNELS and telegram_credentials).
    Long messages are split into multiple sends to stay under Telegram's
    4096-character per-message limit.

    html_mode=True sends with parse_mode HTML (e.g. <a href="...">title</a>
    hyperlinks); if Telegram rejects a chunk's markup (HTTP 400), that chunk is
    resent as plain text so nothing is lost. preview=False turns off link
    preview cards.
    If a channel's own bot can't reach the chat (_bot_cannot_reach: wrong token,
    or Start never pressed in its chat), the message is resent through the main
    bot, since the per-day guards would never send it again; fallback=False
    turns that off.
    Raises an exception if credentials are missing or any request fails.
    """
    token, chat_id = telegram_credentials(channel)

    if not token:
        raise ValueError("TELEGRAM_BOT_TOKEN environment variable is not set")
    if not chat_id:
        raise ValueError("TELEGRAM_CHAT_ID environment variable is not set")

    try:
        _send_chunks(message, token, chat_id, html_mode, preview)
    except urllib.error.HTTPError as e:
        main = telegram_credentials()
        if not fallback or not _bot_cannot_reach(e) or (token, chat_id) == main:
            raise
        print(f"  WARNING: the {channel} bot can't reach the chat (HTTP {e.code} {_error_text(e)}; "
              f"wrong token, or Start not pressed in its chat); sending through the main bot")
        _send_chunks(message, *main, html_mode, preview)


def _error_text(e: urllib.error.HTTPError) -> str:
    """Telegram's error description, e.g. "Bad Request: chat not found" (the body is read once)."""
    if not hasattr(e, "telegram_text"):
        try:
            e.telegram_text = json.loads(e.read().decode("utf-8")).get("description", "")
        except Exception:
            e.telegram_text = ""
    return e.telegram_text


def _bot_cannot_reach(e: urllib.error.HTTPError) -> bool:
    """True when this bot can't deliver to the chat at all: a wrong token (401), a blocked bot (403),
    or a chat that never pressed Start (Telegram answers 400 "chat not found")."""
    return e.code in (401, 403) or (e.code == 400 and "chat not found" in _error_text(e).lower())


def _send_chunks(message: str, token: str, chat_id: str, html_mode: bool, preview: bool) -> None:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    chunks = _chunk_message(message, measure=_visible_len if html_mode else len)
    total = len(chunks)

    def post(fields: dict, idx: int) -> None:
        payload = {"chat_id": chat_id, **fields}
        if not preview:
            payload["link_preview_options"] = {"is_disabled": True}
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            if not result.get("ok"):
                raise RuntimeError(f"Telegram API error (chunk {idx}/{total}): {result}")

    for idx, chunk in enumerate(chunks, 1):
        text = chunk if total == 1 else (chunk if idx == 1 else f"(续 {idx}/{total})\n{chunk}")
        if not html_mode:
            post({"text": text}, idx)
            continue
        try:
            post({"text": text, "parse_mode": "HTML"}, idx)
        except urllib.error.HTTPError as e:
            if e.code != 400 or _bot_cannot_reach(e):
                raise
            print(f"  WARNING: Telegram rejected HTML (chunk {idx}/{total}); resending as plain text")
            # Plain text shows the URLs again, so it can be longer than the HTML chunk.
            for part in _chunk_message(_html_to_plain(text)):
                post({"text": part}, idx)


if __name__ == "__main__":
    # python3 scripts/notify.py --send TEXT : one message through the main bot (sync_reports.sh).
    # python3 scripts/notify.py --test : one line through each bot, no fallback, so a broken bot shows.
    import sys
    sending = len(sys.argv) == 3 and sys.argv[1] == "--send"
    if not sending and sys.argv[1:] != ["--test"]:
        sys.exit("usage: python3 scripts/notify.py --test | --send TEXT")
    env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    if os.path.exists(env_path):  # same rules as run_workflow._load_dotenv
        with open(env_path) as f:
            for line in f:
                key, sep, val = line.strip().partition("=")
                if sep and key and not key.startswith("#"):
                    os.environ.setdefault(key.strip(), val.strip())
    if sending:
        send_telegram(sys.argv[2])
        sys.exit(0)
    failed = 0
    for channel, label in TELEGRAM_CHANNELS.items():
        own_key = f"TELEGRAM_BOT_TOKEN_{channel.upper()}" if channel else ""
        how = ("main bot" if not channel else
               "own bot" if os.environ.get(own_key, "").strip() else f"main bot ({own_key} not set)")
        try:
            send_telegram(f"{label} bot connected", channel=channel, fallback=False)
            result = "sent"
        except urllib.error.HTTPError as e:
            failed += 1
            hint = (" (check the token)" if e.code == 401 else
                    " (press Start in the bot's chat)" if _bot_cannot_reach(e) else "")
            result = f"HTTP {e.code} {_error_text(e)}{hint}"
        except Exception as e:
            failed += 1
            result = f"{type(e).__name__}: {str(e)[:120]}"
        print(f"{channel or 'main':7} {how}: {result}")
    sys.exit(1 if failed else 0)
