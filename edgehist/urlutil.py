from __future__ import annotations

from urllib.parse import quote, unquote, urlsplit, urlunsplit


def normalize_url(url: str | None) -> str:
    if not url:
        return ""
    raw = url.strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    path = quote(unquote(parts.path), safe="/:%@+$,;=-._~!&'()*")
    query = parts.query
    return urlunsplit((scheme, netloc, path, query, ""))


def domain_from_url(url: str | None) -> str:
    if not url:
        return ""
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return ""
    return host.lower()


def domain_matches(domain: str | None, expected: str | None) -> bool:
    if not expected:
        return True
    domain = (domain or "").lower()
    expected = expected.lower().lstrip(".")
    return domain == expected or domain.endswith("." + expected)

