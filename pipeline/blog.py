"""Build the blog JSON from Markdown files in ``blogi/``.

The renderer deliberately supports a small, useful subset of Markdown and
never passes raw HTML through. Blog posts are written as plain text files and
compiled during the normal GitHub Actions run.
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import re
import sys
from dataclasses import dataclass
from datetime import date as date_cls
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from .research import is_http_url

LOG = logging.getLogger(__name__)
HELSINKI = ZoneInfo("Europe/Helsinki")
DEFAULT_BLOG_DIR = Path("blogi")
DEFAULT_BLOG_JSON = Path("site/data/blog.json")
SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,100}$")
_HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
_UNORDERED = re.compile(r"^\s*[-*]\s+(.+)$")
_ORDERED = re.compile(r"^\s*\d+[.)]\s+(.+)$")
_BULLET_OR_NUMBER = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+")
_LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
_INLINE_CODE = re.compile(r"`([^`\n]+)`")


class BlogError(RuntimeError):
    """A malformed blog post or blog configuration."""


@dataclass(frozen=True)
class BlogPost:
    slug: str
    title: str
    date: str
    excerpt: str
    html: str
    reading_time_minutes: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "title": self.title,
            "date": self.date,
            "excerpt": self.excerpt,
            "html": self.html,
            "reading_time_minutes": self.reading_time_minutes,
        }


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def _atomic_write_text(path: Path, text: str) -> bool:
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == text:
                return False
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.replace(temporary, path)
    return True


def _parse_front_matter(text: str) -> tuple[dict[str, str], str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.startswith("---\n"):
        return {}, normalized
    closing = re.search(r"\n---[ \t]*(?:\n|$)", normalized[4:])
    if closing is None:
        raise BlogError("Eturivien (---) lopetus puuttuu.")
    raw_front = normalized[4 : 4 + closing.start()]
    body = normalized[4 + closing.end() :]
    values: dict[str, str] = {}
    for number, raw_line in enumerate(raw_front.splitlines(), 2):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            raise BlogError(f"Eturivin {number} pitää olla muotoa 'avain: arvo'.")
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values, body


def _apply_emphasis(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<em>\1</em>", text)
    return text


def render_inline(text: str) -> str:
    """Escape and render inline Markdown (code, links, bold, italic)."""
    escaped = html.escape(text, quote=False)
    slots: dict[str, str] = {}

    def put(fragment: str) -> str:
        token = f"\x00{len(slots)}\x00"
        slots[token] = fragment
        return token

    def code_replace(match: re.Match[str]) -> str:
        return put(f"<code>{match.group(1)}</code>")

    escaped = _INLINE_CODE.sub(code_replace, escaped)

    def link_replace(match: re.Match[str]) -> str:
        label = match.group(1)
        href = html.unescape(match.group(2)).strip()
        if not is_http_url(href):
            return match.group(0)
        return put(
            f'<a href="{html.escape(href, quote=True)}" target="_blank" '
            f'rel="noopener noreferrer">{_apply_emphasis(label)}</a>'
        )

    escaped = _LINK.sub(link_replace, escaped)
    escaped = _apply_emphasis(escaped)
    for _ in range(3):
        for token, fragment in slots.items():
            escaped = escaped.replace(token, fragment)
    return escaped.replace("\x00", "")


def _is_block_start(line: str) -> bool:
    stripped = line.strip()
    return bool(
        not stripped
        or stripped.startswith("```")
        or stripped.startswith(">")
        or _HEADING.match(stripped)
        or _UNORDERED.match(line)
        or _ORDERED.match(line)
        or re.match(r"^-{3,}\s*$", stripped)
    )


def render_markdown(text: str) -> str:
    """Render a safe subset of Markdown to HTML.

    Supported: headings (levels 1–4), paragraphs, hard line breaks, bold,
    italic, inline code, fenced code blocks, simple ordered/unordered lists,
    blockquotes, links and horizontal rules. Raw HTML is escaped.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n").split("\n")
    blocks: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if not stripped:
            index += 1
            continue

        if stripped.startswith("```"):
            language = stripped[3:].strip()
            index += 1
            code_lines: list[str] = []
            while index < len(lines) and not lines[index].strip().startswith("```"):
                code_lines.append(lines[index])
                index += 1
            if index < len(lines):
                index += 1
            class_attr = ""
            if re.fullmatch(r"[a-zA-Z0-9_+-]{1,20}", language):
                class_attr = f' class="language-{language}"'
            blocks.append(
                f"<pre><code{class_attr}>{html.escape(chr(10).join(code_lines))}</code></pre>"
            )
            continue

        heading = _HEADING.match(stripped)
        if heading:
            level = max(2, min(4, len(heading.group(1))))
            blocks.append(
                f"<h{level}>{render_inline(heading.group(2))}</h{level}>"
            )
            index += 1
            continue

        if re.match(r"^-{3,}\s*$", stripped):
            blocks.append("<hr>")
            index += 1
            continue

        if stripped.startswith(">"):
            quote_lines: list[str] = []
            while index < len(lines) and lines[index].strip().startswith(">"):
                quote_lines.append(re.sub(r"^\s*>\s?", "", lines[index]))
                index += 1
            blocks.append(f"<blockquote>{render_markdown(chr(10).join(quote_lines))}</blockquote>")
            continue

        unordered = _UNORDERED.match(line)
        ordered = _ORDERED.match(line)
        if unordered or ordered:
            pattern = _UNORDERED if unordered else _ORDERED
            items: list[str] = []
            while index < len(lines):
                item_match = pattern.match(lines[index])
                if not item_match:
                    break
                items.append(f"<li>{render_inline(item_match.group(1))}</li>")
                index += 1
            tag = "ul" if unordered else "ol"
            blocks.append(f"<{tag}>{''.join(items)}</{tag}>")
            continue

        paragraph_lines = [line]
        index += 1
        while index < len(lines) and not _is_block_start(lines[index]):
            paragraph_lines.append(lines[index])
            index += 1
        paragraph = render_inline("\n".join(paragraph_lines)).replace("\n", "<br>\n")
        blocks.append(f"<p>{paragraph}</p>")
    return "\n".join(blocks)


def _plain_text(markdown_body: str) -> str:
    text = re.sub(r"```.*?```", " ", markdown_body, flags=re.DOTALL)
    text = _LINK.sub(r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"^\s{0,3}(?:#{1,6}|>|[-*+]|\d+[.)])\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_~]", "", text)
    return " ".join(text.split())


def _excerpt_from_body(markdown_body: str, limit: int = 190) -> str:
    plain = _plain_text(markdown_body)
    if len(plain) <= limit:
        return plain
    shortened = plain[:limit].rsplit(" ", 1)[0].rstrip(" ,.;:!?")
    return shortened + "…"


def _read_date(value: str) -> date_cls | None:
    try:
        return date_cls.fromisoformat(value)
    except ValueError:
        return None


def parse_post(path: Path) -> BlogPost | None:
    """Parse one Markdown file. Returns None for drafts and future posts."""
    slug = path.stem
    if not SLUG_PATTERN.fullmatch(slug):
        raise BlogError(
            f"Tiedoston {path.name} nimi pitää olla pieniä kirjaimia, numeroita ja "
            "väliviivoja (esim. 2026-12-18-ensimmainen-kirjoitus.md)."
        )
    try:
        source = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise BlogError(f"Tiedoston {path.name} lukeminen epäonnistui: {exc}") from exc
    meta, body = _parse_front_matter(source)
    title = " ".join(meta.get("title", "").split())
    if not title:
        raise BlogError(f"Tiedostosta {path.name} puuttuu otsikko (title).")

    date_value = meta.get("date", "").strip()
    if not date_value:
        filename_match = re.match(r"^(\d{4}-\d{2}-\d{2})-", slug)
        if filename_match:
            date_value = filename_match.group(1)
    parsed_date = _read_date(date_value) if date_value else None
    if parsed_date is None:
        raise BlogError(
            f"Tiedoston {path.name} päivämäärä puuttuu tai ei ole muotoa YYYY-MM-DD."
        )

    draft_value = meta.get("draft", "").strip().lower()
    draft = draft_value in {"true", "yes", "1", "kyllä"}
    if draft:
        return None

    body = body.strip()
    if not body:
        raise BlogError(f"Tiedostossa {path.name} ei ole kirjoitusta.")
    rendered = render_markdown(body)
    excerpt = " ".join(meta.get("excerpt", "").split()) or _excerpt_from_body(body)
    words = len(_plain_text(body).split())
    return BlogPost(
        slug=slug,
        title=title,
        date=parsed_date.isoformat(),
        excerpt=excerpt,
        html=rendered,
        reading_time_minutes=max(1, (words + 179) // 180),
    )


def load_posts(
    blog_dir: Path, *, today: date_cls | None = None
) -> list[BlogPost]:
    if not blog_dir.exists():
        return []
    cutoff = today or datetime.now(HELSINKI).date()
    posts: list[BlogPost] = []
    for path in sorted(blog_dir.glob("*.md")):
        if path.name.startswith((".", "_")):
            continue
        post = parse_post(path)
        if post is None:
            continue
        post_date = date_cls.fromisoformat(post.date)
        if post_date > cutoff:
            LOG.info("Blogikirjoitus %s on ajoitettu tulevaisuuteen.", path.name)
            continue
        posts.append(post)
    posts.sort(key=lambda post: (post.date, post.slug), reverse=True)
    return posts


def build_blog(
    blog_dir: Path = DEFAULT_BLOG_DIR,
    output_file: Path = DEFAULT_BLOG_JSON,
    *,
    today: date_cls | None = None,
    now: Callable[[], str] | None = None,
) -> bool:
    """Build ``site/data/blog.json``; return True when its content changed."""
    post_list = [post.to_dict() for post in load_posts(blog_dir, today=today)]
    existing: dict[str, Any] = {}
    if output_file.exists():
        try:
            loaded = json.loads(output_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, ValueError, TypeError):
            existing = {}
    if existing.get("posts") == post_list and "generated_at" in existing:
        return False
    payload = {
        "version": 1,
        "generated_at": (now or _now_utc)(),
        "count": len(post_list),
        "posts": post_list,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    return _atomic_write_text(output_file, text)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m pipeline.blog",
        description="Rakenna blogin JSON site/data/blog.json-tiedostoon blogi/-kansion Markdown-tiedostoista.",
    )
    parser.add_argument("--blog-dir", default=str(DEFAULT_BLOG_DIR))
    parser.add_argument("--output", default=str(DEFAULT_BLOG_JSON))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(message)s",
        stream=sys.stderr,
    )
    try:
        changed = build_blog(Path(args.blog_dir), Path(args.output))
    except BlogError as exc:
        logging.getLogger("blog").error("Blogin rakentaminen epäonnistui: %s", exc)
        return 2
    except Exception:
        logging.getLogger("blog").exception("Blogin rakentaminen kaatui odottamattomaan virheeseen.")
        return 1
    print("Blogi päivitetty." if changed else "Blogi oli jo ajan tasalla.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
