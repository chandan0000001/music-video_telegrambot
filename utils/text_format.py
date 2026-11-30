"""Safe HTML rendering for legacy bot copy and Telegram payload limits."""
import html
import re


def truncate_utf16(text: str, limit: int) -> str:
    """Telegram counts text limits in UTF-16 code units."""
    return str(text).encode('utf-16-le')[:limit * 2].decode('utf-16-le', errors='ignore')


def legacy_to_html(text: str, limit: int = 3500) -> str:
    """Render simple bot bold/code markers while escaping all other content.

    One pass prevents user titles, unmatched markers and nested markup from
    creating malformed Telegram HTML. Underscores remain literal.
    """
    text = truncate_utf16(text, limit)
    pattern = re.compile(r'`([^`\n]+)`|\*\*([^*\n]+)\*\*|\*([^*\n]+)\*')
    result = []
    offset = 0
    for match in pattern.finditer(text):
        result.append(html.escape(text[offset:match.start()]))
        tag = 'code' if match.group(1) is not None else 'b'
        content = next(group for group in match.groups() if group is not None)
        result.append(f'<{tag}>{html.escape(content)}</{tag}>')
        offset = match.end()
    result.append(html.escape(text[offset:]))
    return ''.join(result)


def callback_text(prefix: str, text: str) -> str:
    budget = 64 - len(prefix.encode('utf-8'))
    if budget < 0:
        raise ValueError('Callback prefix exceeds Telegram limit')
    return prefix + text.encode('utf-8')[:budget].decode('utf-8', errors='ignore')


def service_error_html(text: str) -> str:
    """Preserve simple service notices without trusting arbitrary HTML or links."""
    from html.parser import HTMLParser

    class NoticeParser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.parts = []
            self.stack = []

        def handle_starttag(self, tag, attrs):
            if tag in ('b', 'i', 'code'):
                self.stack.append(tag)
                self.parts.append(f'<{tag}>')
            elif tag == 'br':
                self.parts.append('\n')

        def handle_endtag(self, tag):
            if tag in self.stack:
                while self.stack:
                    current = self.stack.pop()
                    self.parts.append(f'</{current}>')
                    if current == tag:
                        break

        def handle_data(self, data):
            self.parts.append(html.escape(data))

    parser = NoticeParser()
    parser.feed(truncate_utf16(text, 3000))
    parser.close()
    parser.parts.extend(f'</{tag}>' for tag in reversed(parser.stack))
    return ''.join(parser.parts)
