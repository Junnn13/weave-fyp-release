"""Provider-neutral public web search with a Brave v1 implementation."""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass

import httpx

from app.schemas.research import SearchResult


BRAVE_WEB_SEARCH_ENDPOINT = "https://api.search.brave.com/res/v1/web/search"
MAX_SEARCH_RESULTS_PER_QUERY = 5


class SearchProviderError(Exception):
    pass


class SearchProviderUnavailable(SearchProviderError):
    pass


class SearchProvider(ABC):
    @abstractmethod
    def search(self, query: str, limit: int) -> list[SearchResult]:
        raise NotImplementedError


@dataclass(frozen=True)
class BraveSearchConfig:
    api_key: str
    endpoint: str = BRAVE_WEB_SEARCH_ENDPOINT
    timeout_seconds: float = 15.0

    @classmethod
    def from_env(cls) -> "BraveSearchConfig":
        api_key = os.getenv("BRAVE_API_KEY", "").strip()
        if not api_key:
            raise SearchProviderUnavailable(
                "BRAVE_API_KEY is required for Brave public web search"
            )
        return cls(api_key=api_key)


class BraveSearchProvider(SearchProvider):
    provider_name = "brave"

    def __init__(
        self, config: BraveSearchConfig, client: httpx.Client | None = None
    ) -> None:
        self.config = config
        self._client = client

    def search(self, query: str, limit: int) -> list[SearchResult]:
        bounded_limit = min(max(limit, 1), MAX_SEARCH_RESULTS_PER_QUERY)
        headers = {
            "Accept": "application/json",
            "X-Subscription-Token": self.config.api_key,
        }
        params = {"q": query, "count": bounded_limit}
        try:
            if self._client is not None:
                response = self._client.get(
                    self.config.endpoint,
                    headers=headers,
                    params=params,
                    timeout=self.config.timeout_seconds,
                )
            else:
                with httpx.Client(timeout=self.config.timeout_seconds) as client:
                    response = client.get(
                        self.config.endpoint, headers=headers, params=params
                    )
            response.raise_for_status()
            payload = response.json()
            raw_results = payload.get("web", {}).get("results", [])
            if not isinstance(raw_results, list):
                raise ValueError("web.results is not a list")
            results = []
            for rank, item in enumerate(raw_results[:bounded_limit], start=1):
                if not isinstance(item, dict):
                    raise ValueError("search result is not an object")
                results.append(
                    SearchResult(
                        title=item["title"],
                        url=item["url"],
                        snippet=item.get("description") or "",
                        rank=rank,
                        provider=self.provider_name,
                        query=query,
                    )
                )
            return results
        except SearchProviderError:
            raise
        except Exception as exc:
            raise SearchProviderError("Brave web search failed") from exc
