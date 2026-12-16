from app.formatting import strip_markdown


def test_markdown_is_removed_and_link_is_preserved():
    text = "## Hello\n**bold** and [site](https://example.com)"
    cleaned, citations = strip_markdown(text, [])

    assert cleaned == "Hello\nbold and site"
    assert citations == [(15, 19, "https://example.com")]


def test_markdown_inside_code_is_not_modified():
    text = "Use `**literal**` here"
    cleaned, citations = strip_markdown(text, [])

    assert cleaned == text
    assert citations == []
