"""Resolve public TikTok shares without fetching arbitrary redirect targets."""
import re
from urllib.parse import urljoin, urlsplit
import httpx

SHORT = re.compile(r'https?://(?:(?:vt|vm)\.tiktok\.com|(?:www\.)?tiktok\.com/t)/([a-zA-Z0-9_-]+)/?', re.I)
BEST = 'best[ext=mp4]/best/bestvideo+bestaudio'


def canonical(url):
    try:
        u = urlsplit(url)
    except ValueError:
        return None
    if u.scheme not in ('http', 'https') or u.netloc.lower() not in (
            'www.tiktok.com', 'tiktok.com', 'm.tiktok.com'):
        return None
    match = re.fullmatch(r'/(?:(@[a-zA-Z0-9_.-]+|share)/video|v|embed)/(\d{8,24})(?:\.html)?/?', u.path)
    if match:
        return f'https://www.tiktok.com/{match[1] or "share"}/video/{match[2]}'


def prepare(url):
    url = url.strip()
    direct = canonical(url)
    if direct:
        return direct, True
    clean = url.split('?', 1)[0].split('#', 1)[0]
    if not SHORT.fullmatch(clean):
        return url, False
    clean = 'https://' + clean.split('://', 1)[1]
    # Some short links redirect on GET only. Keep yt-dlp's native resolver
    # as a fallback when there is no recognized public video redirect.
    try:
        with httpx.stream('GET', clean, follow_redirects=False, timeout=5, trust_env=False) as response:
            if response.status_code in (401, 403, 429):
                raise ValueError(f'TikTok HTTP error {response.status_code}')
            if response.is_redirect:
                target = canonical(urljoin(clean, response.headers.get('location', '')))
                if target:
                    return target, True
    except httpx.HTTPError:
        pass
    return clean, True
