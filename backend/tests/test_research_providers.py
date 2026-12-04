from __future__ import annotations

import io
import json
import subprocess

import httpx
import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.research.fetch import (
    MAX_FETCHED_TEXT_CHARACTERS,
    MAX_RESPONSE_BODY_BYTES,
    FetchError,
    SafeHttpFetcher,
    validate_public_url,
)
from app.research.pdf_extract import extract_pdf_text
from app.research.search import (
    BRAVE_WEB_SEARCH_ENDPOINT,
    BraveSearchConfig,
    BraveSearchProvider,
    SearchProviderError,
    SearchProviderUnavailable,
)
from app.llm.deepseek import DeepSeekConfig, DeepSeekProvider


PUBLIC_IP = ["93.184.216.34"]


def tiny_pdf(*, text: str | None = "Synthetic official guidance", encrypted: bool = False) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    if text is not None:
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({
                NameObject("/F1"): DictionaryObject({
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }),
            }),
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 72 200 Td ({text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("synthetic-password")
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_deepseek_global_default_and_json_request_contract_are_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.delenv("DEEPSEEK_MAX_TOKENS", raising=False)
    monkeypatch.delenv("DEEPSEEK_REASONING_EFFORT", raising=False)
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "{}"}, "finish_reason": "stop"}
                ]
            },
        )

    config = DeepSeekConfig.from_env()
    provider = DeepSeekProvider(
        config,
        httpx.Client(transport=httpx.MockTransport(handler)),
    )
    provider.complete_json(system_prompt="system", user_prompt="user")

    payload = json.loads(captured[0].content)
    assert config.max_tokens == 512
    assert config.reasoning_effort == "low"
    assert payload == {
        "model": "deepseek-flash",
        "messages": [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "user"},
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": 512,
        "reasoning_effort": "low",
    }


def test_deepseek_provider_preserves_bounded_finish_reason() -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={
                "id": "synthetic-request",
                "model": "synthetic-deepseek",
                "choices": [
                    {
                        "message": {"content": '{"summary":"partial"}'},
                        "finish_reason": "length",
                    }
                ],
                "usage": {"completion_tokens": 512},
            },
        )
    )
    provider = DeepSeekProvider(
        DeepSeekConfig(api_key="test-key"),
        httpx.Client(transport=transport),
    )

    response = provider.complete_json(system_prompt="system", user_prompt="user")

    assert response.finish_reason == "length"


def test_brave_request_headers_endpoint_and_normal_results() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "web": {
                    "results": [
                        {
                            "title": "Official guidance",
                            "url": "https://agency.gov/guidance?x=1",
                            "description": "Current public guidance.",
                        }
                    ]
                }
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = BraveSearchProvider(BraveSearchConfig(api_key="test-key"), client)
    results = provider.search("synthetic regulation", 5)

    assert str(captured[0].url).startswith(BRAVE_WEB_SEARCH_ENDPOINT)
    assert captured[0].headers["x-subscription-token"] == "test-key"
    assert captured[0].url.params["q"] == "synthetic regulation"
    assert captured[0].url.params["count"] == "5"
    assert results[0].url == "https://agency.gov/guidance?x=1"
    assert results[0].rank == 1 and results[0].provider == "brave"


def test_missing_brave_api_key_is_controlled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    with pytest.raises(SearchProviderUnavailable, match="BRAVE_API_KEY"):
        BraveSearchConfig.from_env()


def test_brave_empty_results_are_valid() -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"web": {"results": []}})
    )
    provider = BraveSearchProvider(
        BraveSearchConfig(api_key="test-key"), httpx.Client(transport=transport)
    )
    assert provider.search("nothing", 5) == []


@pytest.mark.parametrize(
    "payload",
    ({"web": {"results": "bad"}}, {"web": {"results": [{}]}}, ["not", "object"]),
)
def test_malformed_brave_response_is_controlled(payload) -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=json.dumps(payload))
    )
    provider = BraveSearchProvider(
        BraveSearchConfig(api_key="test-key"), httpx.Client(transport=transport)
    )
    with pytest.raises(SearchProviderError, match="Brave web search failed"):
        provider.search("synthetic", 5)


def test_brave_result_limit_is_bounded_to_five() -> None:
    seen_count: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_count.append(request.url.params["count"])
        return httpx.Response(200, json={"web": {"results": []}})

    provider = BraveSearchProvider(
        BraveSearchConfig(api_key="test-key"),
        httpx.Client(transport=httpx.MockTransport(handler)),
    )
    provider.search("synthetic", 99)
    assert seen_count == ["5"]


@pytest.mark.parametrize(
    "url",
    (
        "file:///etc/passwd",
        "ftp://example.com/file",
        "data:text/plain,hello",
        "javascript:alert(1)",
    ),
)
def test_non_web_schemes_are_rejected(url: str) -> None:
    with pytest.raises(FetchError, match="HTTP and HTTPS"):
        validate_public_url(url, lambda host: PUBLIC_IP)


@pytest.mark.parametrize(
    "url",
    (
        "http://localhost/",
        "http://intranet/",
        "http://127.0.0.1/",
        "http://10.0.0.1/",
        "http://192.168.1.1/",
        "http://172.16.0.1/",
        "http://[::1]/",
        "http://169.254.169.254/latest/meta-data/",
    ),
)
def test_local_private_and_metadata_destinations_are_rejected(url: str) -> None:
    with pytest.raises(FetchError) as captured:
        validate_public_url(url, lambda host: PUBLIC_IP)
    assert captured.value.code == "private_destination"


def test_public_hostname_resolving_to_private_ip_is_rejected() -> None:
    with pytest.raises(FetchError) as captured:
        validate_public_url("https://public-looking.example/", lambda host: ["10.1.2.3"])
    assert captured.value.code == "private_destination"


def test_dns_resolution_failure_is_controlled_before_http() -> None:
    def failed_resolver(_host: str) -> list[str]:
        raise OSError("synthetic resolver detail must remain internal")

    with pytest.raises(FetchError) as captured:
        validate_public_url("https://unresolvable.example/", failed_resolver)

    assert captured.value.code == "dns_failure"
    assert str(captured.value) == "Public hostname could not be resolved"
    assert "synthetic resolver detail" not in str(captured.value)


def test_normal_https_html_is_cleaned_without_executing_script() -> None:
    html = """
    <html><head><title>Public Guidance</title><style>.x{}</style></head>
    <body><nav>Menu noise</nav><h1>Requirement</h1>
    <p>Keep records for five years.</p>
    <script>throw new Error('must never run')</script></body></html>
    """
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, headers={"content-type": "text/html"}, content=html
        )
    )
    fetcher = SafeHttpFetcher(
        httpx.Client(transport=transport), resolver=lambda host: PUBLIC_IP
    )
    result = fetcher.fetch("https://agency.gov/rule")
    assert result.title == "Public Guidance"
    assert "Keep records for five years" in result.text
    assert "Menu noise" not in result.text
    assert "must never run" not in result.text


def test_normal_http_plain_text_is_supported() -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, headers={"content-type": "text/plain"}, text="Public notice"
        )
    )
    result = SafeHttpFetcher(
        httpx.Client(transport=transport), resolver=lambda host: PUBLIC_IP
    ).fetch("http://example.com/notice")
    assert result.text == "Public notice"


def test_redirect_to_private_destination_is_rejected_before_second_request() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://127.0.0.1/secret"})

    fetcher = SafeHttpFetcher(
        httpx.Client(transport=httpx.MockTransport(handler)),
        resolver=lambda host: PUBLIC_IP,
    )
    with pytest.raises(FetchError) as captured:
        fetcher.fetch("https://example.com/start")
    assert captured.value.code == "private_destination"
    assert len(calls) == 1


def test_oversized_response_is_rejected() -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            content=b"x" * (MAX_RESPONSE_BODY_BYTES + 1),
        )
    )
    fetcher = SafeHttpFetcher(
        httpx.Client(transport=transport), resolver=lambda host: PUBLIC_IP
    )
    with pytest.raises(FetchError) as captured:
        fetcher.fetch("https://example.com/large")
    assert captured.value.code == "body_too_large"


def test_unsupported_content_type_is_controlled() -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, headers={"content-type": "application/octet-stream"}, content=b"%PDF"
        )
    )
    fetcher = SafeHttpFetcher(
        httpx.Client(transport=transport), resolver=lambda host: PUBLIC_IP
    )
    with pytest.raises(FetchError) as captured:
        fetcher.fetch("https://example.com/file.pdf")
    assert captured.value.code == "unsupported_content_type"


def test_public_pdf_text_has_page_locator_and_bounded_metadata() -> None:
    content = tiny_pdf()
    fetcher = SafeHttpFetcher(
        httpx.Client(transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, headers={"content-type": "application/pdf"}, content=content
            )
        )),
        resolver=lambda host: PUBLIC_IP,
    )

    result = fetcher.fetch("https://agency.gov.my/guidance.pdf")

    assert result.content_type == "application/pdf"
    assert result.text == "[Page 1] Synthetic official guidance"
    assert result.page_count == result.pages_extracted == 1
    assert result.body_bytes == len(content)
    assert result.truncated is False


@pytest.mark.parametrize(
    ("content", "expected"),
    (
        (b"%PDF-broken", "pdf_invalid"),
        (tiny_pdf(text=None), "pdf_no_text"),
        (tiny_pdf(encrypted=True), "pdf_encrypted"),
    ),
)
def test_malformed_scanned_or_encrypted_pdf_fails_safely(content: bytes, expected: str) -> None:
    fetcher = SafeHttpFetcher(
        httpx.Client(transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, headers={"content-type": "application/pdf"}, content=content
            )
        )),
        resolver=lambda host: PUBLIC_IP,
    )

    with pytest.raises(FetchError) as captured:
        fetcher.fetch("https://agency.gov.my/guidance.pdf")
    assert captured.value.code == expected


def test_oversized_pdf_is_rejected_before_parser_invocation() -> None:
    content = b"%PDF-" + b"x" * MAX_RESPONSE_BODY_BYTES
    fetcher = SafeHttpFetcher(
        httpx.Client(transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, headers={"content-type": "application/pdf"}, content=content
            )
        )),
        resolver=lambda host: PUBLIC_IP,
    )

    with pytest.raises(FetchError) as captured:
        fetcher.fetch("https://agency.gov.my/oversized.pdf")
    assert captured.value.code == "body_too_large"


def test_pdf_parser_timeout_is_a_controlled_fetch_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def timed_out(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 10)

    monkeypatch.setattr("app.research.pdf_extract.subprocess.run", timed_out)
    with pytest.raises(FetchError) as captured:
        extract_pdf_text(b"%PDF-synthetic")
    assert captured.value.code == "pdf_timeout"


def test_empty_page_content_is_controlled() -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, headers={"content-type": "text/html"}, content="<script>x()</script>"
        )
    )
    fetcher = SafeHttpFetcher(
        httpx.Client(transport=transport), resolver=lambda host: PUBLIC_IP
    )
    with pytest.raises(FetchError) as captured:
        fetcher.fetch("https://example.com/empty")
    assert captured.value.code == "empty_content"


def test_extracted_web_text_limit_sets_truncation_metadata() -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            content=b"x" * (MAX_FETCHED_TEXT_CHARACTERS + 1),
        )
    )
    result = SafeHttpFetcher(
        httpx.Client(transport=transport), resolver=lambda host: PUBLIC_IP
    ).fetch("https://example.com/long")
    assert len(result.text) == MAX_FETCHED_TEXT_CHARACTERS
    assert result.truncated is True


def test_fetch_timeout_is_controlled() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("synthetic timeout", request=request)

    fetcher = SafeHttpFetcher(
        httpx.Client(transport=httpx.MockTransport(handler)),
        resolver=lambda host: PUBLIC_IP,
    )
    with pytest.raises(FetchError) as captured:
        fetcher.fetch("https://example.com/slow")
    assert captured.value.code == "fetch_transport_error"
