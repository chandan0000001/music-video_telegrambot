"""Export only selected media-site cookies, without exposing unrelated sessions.

This exports an existing browser session; it does not establish that the session
is still valid on another machine or guarantee that YouTube accepts its IP.
"""
import argparse
import copy
import http.cookiejar
import os
import tempfile
from pathlib import Path

YOUTUBE_DOMAINS = ("youtube.com", "google.com", "google.co.in")
SOCIAL_DOMAINS = ("instagram.com", "twitter.com", "x.com")


def write_scoped_cookies(cookies, target: Path, domains=YOUTUBE_DOMAINS) -> int:
    """Atomically save unexpired, allowlisted cookies with owner-only permissions."""
    selected = []
    for cookie in cookies:
        domain = cookie.domain.lstrip('.').lower()
        if not cookie.is_expired() and any(domain == d or domain.endswith('.' + d) for d in domains):
            exported = copy.deepcopy(cookie)
            if exported.has_nonstandard_attr("HttpOnly"):
                exported.set_nonstandard_attr("HTTPOnly", "")
            selected.append(exported)
    if not selected:
        raise ValueError("No matching unexpired cookies found; existing cookie file was kept.")

    target = Path(target)
    fd, name = tempfile.mkstemp(prefix='.media-cookies-', dir=target.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        jar = http.cookiejar.MozillaCookieJar(str(temporary))
        for cookie in selected:
            jar.set_cookie(cookie)
        jar.save(ignore_discard=True, ignore_expires=False)
        os.chmod(temporary, 0o600)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return len(selected)


def sync_chrome_cookies(browser: str = "chrome", output_path: Path | None = None, *, include_social: bool = False) -> int:
    from yt_dlp.cookies import extract_cookies_from_browser

    target = output_path or (Path(__file__).resolve().parent.parent / 'cookies.txt')
    domains = YOUTUBE_DOMAINS + SOCIAL_DOMAINS if include_social else YOUTUBE_DOMAINS
    return write_scoped_cookies(extract_cookies_from_browser(browser), target, domains)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('browser', nargs='?', default='chrome')
    parser.add_argument('output', nargs='?', type=Path)
    parser.add_argument('--include-social', action='store_true', help='Also include Instagram, Twitter and X cookies.')
    args = parser.parse_args()
    try:
        total = sync_chrome_cookies(args.browser, args.output, include_social=args.include_social)
        print(f'Saved {total} scoped cookies with mode 0600.')
    except Exception as exc:
        # Browser/keyring exceptions may contain account details; do not echo them.
        parser.exit(1, f'Cookie export failed ({type(exc).__name__}); existing output was not replaced.\n')
