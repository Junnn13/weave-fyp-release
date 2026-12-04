"""SSRF-hardened bounded retrieval for ordinary public webpages."""

from __future__ import annotations

import ipaddress
import re
import socket
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from app.schemas.research import FetchedSource


DEFAULT_FETCH_TIMEOUT_SECONDS = 15.0
MAX_RESPONSE_BODY_BYTES = 2 * 1024 * 1024
MAX_FETCHED_TEXT_CHARACTERS = 40_000
MAX_REDIRECTS = 3
MAX_FETCH_ATTEMPTS = 2
RETRYABLE_FETCH_CODES = frozenset({"fetch_transport_error", "http_rate_limited", "http_unavailable"})
SUPPORTED_WEB_CONTENT_TYPES = frozenset({"text/html", "text/plain", "application/pdf"})


class FetchError(Exception):
    def __init__(self, code: str, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class FetchProvider(ABC):
    @abstractmethod
    def fetch(self, url: str) -> FetchedSource:
        raise NotImplementedError


class _ReadableHTMLParser(HTMLParser):
    _ignored = frozenset({"script", "style", "nav", "noscript", "svg"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._ignored_depth = 0
        self._in_title = False
        self.parts: list[str] = []
        self.title_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        lowered = tag.lower()
        if lowered in self._ignored:
            self._ignored_depth += 1
        elif lowered == "title" and self._ignored_depth == 0:
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in self._ignored and self._ignored_depth:
            self._ignored_depth -= 1
        elif lowered == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._ignored_depth:
            return
        if self._in_title:
            self.title_parts.append(data)
        self.parts.append(data)


def html_to_text(content: str) -> tuple[str, str | None]:
    parser = _ReadableHTMLParser()
    parser.feed(content)
    parser.close()
    text = re.sub(r"\s+", " ", " ".join(parser.parts)).strip()
    title = re.sub(r"\s+", " ", " ".join(parser.title_parts)).strip() or None
    return text, title


def _default_resolver(hostname: str) -> list[str]:
    return sorted(
        {
            item[4][0]
            for item in socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
        }
    )


def validate_public_url(
    url: str, resolver: Callable[[str], list[str]] = _default_resolver
) -> None:
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise FetchError("disallowed_scheme", "Only HTTP and HTTPS URLs are allowed")
    if parsed.username or parsed.password:
        raise FetchError("embedded_credentials", "URLs with credentials are not allowed")
    hostname = (parsed.hostname or "").rstrip(".").lower()
    if not hostname:
        raise FetchError("invalid_url", "URL has no hostname")
    if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(
        (".localhost", ".local", ".internal")
    ):
        raise FetchError("private_destination", "Local/internal hostnames are not allowed")
    try:
        addresses = [str(ipaddress.ip_address(hostname))]
    except ValueError:
        if "." not in hostname:
            raise FetchError(
                "private_destination", "Single-label/internal hostnames are not allowed"
            )
        try:
            addresses = resolver(hostname)
        except Exception as exc:
            raise FetchError("dns_failure", "Public hostname could not be resolved") from exc
    if not addresses:
        raise FetchError("dns_failure", "Public hostname resolved to no addresses")
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise FetchError("dns_failure", "Resolver returned an invalid address") from exc
        if not ip.is_global:
            raise FetchError(
                "private_destination", "URL resolves to a non-public IP address"
            )


class SafeHttpFetcher(FetchProvider):
    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        resolver: Callable[[str], list[str]] = _default_resolver,
        timeout_seconds: float = DEFAULT_FETCH_TIMEOUT_SECONDS,
    ) -> None:
        self._client = client
        self._resolver = resolver
        self.timeout_seconds = timeout_seconds

    def fetch(self, url: str) -> FetchedSource:
        last_error: FetchError | None = None
        for attempt in range(1, MAX_FETCH_ATTEMPTS + 1):
            try:
                if self._client is not None:
                    return self._fetch_with_client(self._client, url)
                with httpx.Client(timeout=self.timeout_seconds) as client:
                    return self._fetch_with_client(client, url)
            except FetchError as exc:
                last_error = exc
                if exc.code not in RETRYABLE_FETCH_CODES or attempt >= MAX_FETCH_ATTEMPTS:
                    raise
                time.sleep(0.1)
        assert last_error is not None
        raise last_error

    def _fetch_with_client(self, client: httpx.Client, url: str) -> FetchedSource:
        current = url
        for redirect_count in range(MAX_REDIRECTS + 1):
            validate_public_url(current, self._resolver)
            try:
                with client.stream(
                    "GET",
                    current,
                    follow_redirects=False,
                    timeout=self.timeout_seconds,
                ) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise FetchError(
                                "invalid_redirect", "Redirect has no destination"
                            )
                        if redirect_count == MAX_REDIRECTS:
                            raise FetchError(
                                "redirect_limit", "Too many webpage redirects"
                            )
                        current = urljoin(current, location)
                        continue

                    try:
                        response.raise_for_status()
                    except httpx.HTTPStatusError as exc:
                        status = exc.response.status_code
                        if status == 401:
                            code = "http_unauthorized"
                        elif status == 403:
                            code = "http_forbidden"
                        elif status == 404:
                            code = "http_not_found"
                        elif status == 429:
                            code = "http_rate_limited"
                        elif status >= 500:
                            code = "http_unavailable"
                        else:
                            code = "http_error"
                        raise FetchError(
                            code,
                            f"Webpage returned HTTP {status}",
                            status_code=status,
                        ) from exc
                    declared_length = response.headers.get("content-length")
                    if declared_length and int(declared_length) > MAX_RESPONSE_BODY_BYTES:
                        raise FetchError(
                            "body_too_large", "Webpage exceeds the response size limit"
                        )
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_RESPONSE_BODY_BYTES:
                            raise FetchError(
                                "body_too_large",
                                "Webpage exceeds the response size limit",
                            )
                    raw = bytes(body)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                raise FetchError("fetch_transport_error", "Webpage retrieval failed") from exc
            except ValueError as exc:
                raise FetchError("invalid_response", "Invalid webpage response metadata") from exc
            content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
            if content_type not in SUPPORTED_WEB_CONTENT_TYPES:
                raise FetchError(
                    "unsupported_content_type",
                    f"Unsupported webpage content type: {content_type or '<missing>'}",
                )
            page_count = pages_extracted = None
            pdf_truncated = False
            if content_type == "application/pdf":
                from app.research.pdf_extract import extract_pdf_text

                extracted = extract_pdf_text(raw)
                text = str(extracted["text"])
                title = None
                page_count = int(extracted["page_count"])
                pages_extracted = int(extracted["pages_extracted"])
                pdf_truncated = bool(extracted["truncated"])
            else:
                decoded = raw.decode(response.encoding or "utf-8", errors="replace")
                if content_type == "text/html":
                    text, title = html_to_text(decoded)
                else:
                    text, title = re.sub(r"\s+", " ", decoded).strip(), None
            if not text:
                raise FetchError("empty_content", "Webpage has no usable text content")
            # Some public sites return HTTP 200 for short error pages (observed
            # on SSM's SharePoint site). They are not retrieved source evidence.
            error_titles = {"error", "file not found", "page not found", "404", "404 not found", "access denied"}
            if (content_type == "text/html" and len(text) < 2_000
                    and (title or "").strip().casefold() in error_titles
                    and re.search(r"\b(?:file not found|page not found|access denied)\b", text, re.I)):
                raise FetchError(
                    "unusable_error_page", "Webpage returned an error page instead of source content"
                )
            truncated = pdf_truncated or len(text) > MAX_FETCHED_TEXT_CHARACTERS
            return FetchedSource(
                url=current,
                title=title,
                content_type=content_type,
                text=text[:MAX_FETCHED_TEXT_CHARACTERS],
                status_code=response.status_code,
                body_bytes=len(raw),
                truncated=truncated,
                page_count=page_count,
                pages_extracted=pages_extracted,
            )
        raise AssertionError("unreachable")
