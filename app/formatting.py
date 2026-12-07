"""Убирает Markdown-разметку из ответа, не сбивая позиции ссылок."""
import re

CODE = re.compile(r"```.*?```|`[^`\n]+`", re.S)
LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")
BOLD = re.compile(r"\*\*(?=\S)([^\n]+?)(?<=\S)\*\*")
HEADER = re.compile(r"^#{1,6}[ \t]+", re.M)


def strip_markdown(
    text: str,
    citations: list[tuple[int, int, str]],
) -> tuple[str, list[tuple[int, int, str]]]:
    code = [m.span() for m in CODE.finditer(text)]

    def in_code(position: int) -> bool:
        return any(start <= position < end for start, end in code)

    removed: set[int] = set()
    links = []

    for m in LINK.finditer(text):
        if not in_code(m.start()):
            removed.update(range(m.start(), m.start(1)))
            removed.update(range(m.end(1), m.end()))
            links.append((m.start(1), m.end(1), m.group(2)))

    for m in BOLD.finditer(text):
        if not in_code(m.start()):
            removed.update(range(m.start(), m.start(1)))
            removed.update(range(m.end(1), m.end()))

    for m in HEADER.finditer(text):
        if not in_code(m.start()):
            removed.update(range(m.start(), m.end()))

    # new_position[i] — позиция символа i в очищенном тексте.
    new_position = []
    kept = []
    for index, char in enumerate(text):
        new_position.append(len(kept))
        if index not in removed:
            kept.append(char)
    new_position.append(len(kept))

    # Цитаты, пересекающиеся с Markdown-ссылками, заменяются самими ссылками.
    link_spans = [
        m.span() for m in LINK.finditer(text) if not in_code(m.start())
    ]
    others = [
        c for c in citations
        if not any(c[0] < end and start < c[1] for start, end in link_spans)
    ]

    result = []
    for start, end, url in sorted(links + others):
        new_start, new_end = new_position[start], new_position[end]
        if new_start < new_end:
            result.append((new_start, new_end, url))

    return "".join(kept), result
