"""Unit tests for SystemProxyDetector."""

import logging
import os
import urllib.request
from unittest.mock import patch
from academic_guardrail.core.proxy_detector import SystemProxyDetector


def test_system_proxy_detector_env():
    with patch.dict(os.environ, {"HTTPS_PROXY": "http://127.0.0.1:7890"}, clear=True):
        proxy = SystemProxyDetector.get_active_proxy()
        assert proxy == "http://127.0.0.1:7890"


def test_auto_inject_proxy(caplog):
    route = "http://demo-user:demo-password@proxy.example.invalid:8080"
    with patch.dict(os.environ, {}, clear=True), patch.object(urllib.request, "getproxies", return_value={}), \
         patch.object(SystemProxyDetector, "get_windows_registry_proxy", return_value=route), \
         caplog.at_level(logging.DEBUG, logger="academic_guardrail.core.proxy_detector"):
        assert SystemProxyDetector.auto_inject_system_proxy() == route
        assert all(os.environ[key] == route for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"))
    assert "demo-user" not in caplog.text and "demo-password" not in caplog.text
