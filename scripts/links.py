"""
links.py — Short link references for LLM prompts.

Google News URLs run to hundreds of characters. The model sees "ref:12" instead
and writes [Reuters](ref:12); expand() puts the real URLs back. Links to anything
that was not in the input become plain text, so no invented URL survives.
"""

import re

_MD_URL = re.compile(r"\]\((https?://[^)\s]+)\)")
_REF_LINK = re.compile(r"\[([^\[\]]+)\]\(((?:[\s,;]*ref:\d+)+)\s*\)")
_BARE_REF = re.compile(r"\[?\bref:(\d+)\b\]?")
_URL_LINK = re.compile(r"\[([^\[\]]+)\]\((https?://[^)\s]+)\)")


class LinkRefs:
    def __init__(self):
        self.urls = []
        self._ids = {}

    def add(self, url: str) -> str:
        """The ref for a URL (the same URL always gets the same one)."""
        if url not in self._ids:
            self.urls.append(url)
            self._ids[url] = f"ref:{len(self.urls)}"
        return self._ids[url]

    def shorten(self, markdown: str) -> str:
        """Replace the URL of every markdown link with its ref."""
        return _MD_URL.sub(lambda m: f"]({self.add(m.group(1))})", markdown)

    def _url(self, n) -> str:
        n = int(n)
        return self.urls[n - 1] if 1 <= n <= len(self.urls) else ""

    def expand(self, markdown: str) -> str:
        """Replace refs with their URLs; unknown refs and URLs become plain text."""
        def ref_link(m):
            urls = [u for u in map(self._url, re.findall(r"ref:(\d+)", m.group(2))) if u]
            return ", ".join(f"[{m.group(1)}]({u})" for u in urls) or m.group(1)

        def bare(m):
            url = self._url(m.group(1))
            return f"[link]({url})" if url else ""

        text = _URL_LINK.sub(
            lambda m: m.group(0) if m.group(2) in self._ids else m.group(1), markdown)
        return _BARE_REF.sub(bare, _REF_LINK.sub(ref_link, text))
