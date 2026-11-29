"""Unit tests for AcademicHttpClient connection pooling & retry behavior."""

import asyncio
import os
import urllib.request
from unittest.mock import patch

import httpx
import pytest

from academic_guardrail.core.proxy_detector import SystemProxyDetector
from academic_guardrail.providers.http_client import AcademicHttpClient


def test_http_client_initialization():
    async def _test():
        client = AcademicHttpClient(email="test@example.com", timeout=5.0, max_retries=2)
        assert client.email == "test@example.com"
        assert "test@example.com" in client.user_agent
        assert client.timeout == 5.0
        await client.close()
    asyncio.run(_test())


def test_http_client_context_manager():
    async def _test():
        async with AcademicHttpClient(email="test@example.com") as client:
            assert client._client is not None
        assert client._client is None or client._client.is_closed
    asyncio.run(_test())


@pytest.mark.asyncio
@pytest.mark.parametrize("routes", [
    {"HTTPS_PROXY": "http://secure-proxy.example.invalid:8080", "NO_PROXY": "catalog.example.invalid"},
    {"HTTP_PROXY": "http://plain-proxy.example.invalid:8080", "HTTPS_PROXY": "http://secure-proxy.example.invalid:8080",
     "NO_PROXY": "catalog.example.invalid"},
    {"NO_PROXY": "*"},
])
async def test_provider_honors_configured_proxy_routes_when_opened_and_reopened(routes):
    # Ask the real HTTPX router which transport it selected. No request is sent.
    with patch.dict(os.environ, routes, clear=True), \
         patch.object(urllib.request, "getproxies", urllib.request.getproxies_environment), \
         patch("httpx._utils.getproxies", urllib.request.getproxies_environment), \
         patch.object(SystemProxyDetector, "get_windows_registry_proxy", side_effect=AssertionError("unexpected proxy discovery")), \
         patch.object(SystemProxyDetector, "probe_local_proxy_ports", side_effect=AssertionError("unexpected proxy discovery")):
        provider = AcademicHttpClient()
        for _ in range(2):
            client = await provider.get_client()
            try:
                assert client._transport_for_url(httpx.URL("https://catalog.example.invalid")) is client._transport
                plain = client._transport_for_url(httpx.URL("http://provider.example.invalid"))
                secure = client._transport_for_url(httpx.URL("https://provider.example.invalid"))
                assert (plain is not client._transport) == ("HTTP_PROXY" in routes)
                assert (secure is not client._transport) == ("HTTPS_PROXY" in routes)
                if "HTTP_PROXY" in routes:
                    assert plain is not secure
                assert "ALL_PROXY" not in os.environ
            finally:
                await provider.close()
