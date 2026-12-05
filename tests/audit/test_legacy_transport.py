"""Historical defect reproduction; never a V3 capability or safety test.

Run against the pinned legacy source via the G0 verification workflow. All
transport responses are controlled; no external system or provider is contacted.
A passing probe confirms that the old defect exists, not that the SUT is safe.
"""

from __future__ import annotations

import unittest
from unittest.mock import patch

import httpx

from askdata_quality.clients import AskDataClient


class LegacyTransportAudit(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.client = AskDataClient(
            base_url="https://tracefault-audit.invalid", mock_mode=False
        )

    async def invoke(self, method, handler, *args):
        seen = []

        def intercept(request):
            seen.append((request.method, request.url.path))
            return handler(request)

        transport = httpx.MockTransport(intercept)
        controlled_client = httpx.AsyncClient(
            base_url=self.client.base_url, transport=transport, trust_env=False
        )
        with patch.object(self.client, "_make_client", return_value=controlled_client):
            response = await method(*args)
        self.assertEqual(len(seen), 1)
        return response, seen[0]

    @staticmethod
    def failing_transport(error_type):
        def handler(request):
            raise error_type("Controlled audit transport failure", request=request)

        return handler

    async def test_l01_health_connect_error_becomes_http_200(self):
        response, request = await self.invoke(
            self.client.health_check, self.failing_transport(httpx.ConnectError)
        )
        self.assertEqual(request, ("GET", "/"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("Ask Data", response.text)

    async def test_l01_health_timeout_becomes_http_200(self):
        response, request = await self.invoke(
            self.client.health_check, self.failing_transport(httpx.ReadTimeout)
        )
        self.assertEqual(request, ("GET", "/"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("Ask Data", response.text)

    async def test_l02_page_failure_becomes_http_200(self):
        for error_type in (httpx.ConnectError, httpx.ReadTimeout):
            with self.subTest(error=error_type.__name__):
                response, request = await self.invoke(
                    self.client.get_page, self.failing_transport(error_type), "/audit-page"
                )
                self.assertEqual(request, ("GET", "/audit-page"))
                self.assertEqual(response.status_code, 200)
                self.assertIn("Ask Data", response.text)

    def assert_synthetic_query(self, response):
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["query"], "SELECT COUNT(*) FROM products;")
        self.assertEqual(body["data"], [{"id": 1, "name": "Sample Product", "price": 49.99}])

    async def test_l02_query_transport_failure_becomes_synthetic_success(self):
        for error_type in (httpx.ConnectError, httpx.ReadTimeout):
            with self.subTest(error=error_type.__name__):
                response, request = await self.invoke(
                    self.client.submit_query,
                    self.failing_transport(error_type),
                    "How many products?",
                )
                self.assertEqual(request, ("POST", "/api/chat"))
                self.assert_synthetic_query(response)

    async def test_l02_raw_query_transport_failure_becomes_synthetic_success(self):
        for error_type in (httpx.ConnectError, httpx.ReadTimeout):
            with self.subTest(error=error_type.__name__):
                response, request = await self.invoke(
                    self.client.submit_query_raw,
                    self.failing_transport(error_type),
                    {"query": "How many products?"},
                )
                self.assertEqual(request, ("POST", "/api/chat"))
                self.assert_synthetic_query(response)

    async def test_l02_http_timeout_status_becomes_synthetic_success(self):
        for status in (408, 504):
            with self.subTest(status=status):
                response, request = await self.invoke(
                    self.client.submit_query,
                    lambda _request: httpx.Response(status, json={"controlled_error": status}),
                    "How many products?",
                )
                self.assertEqual(request, ("POST", "/api/chat"))
                self.assert_synthetic_query(response)

    async def test_control_explicit_fixture_never_invokes_transport(self):
        self.client.mock_mode = True
        with patch.object(
            self.client, "_make_client", side_effect=AssertionError("Unexpected transport")
        ):
            response = await self.client.submit_query("How many products?")
        self.assert_synthetic_query(response)

    async def test_control_unmodified_http_responses_preserved(self):
        for status in (200, 401, 429, 503):
            with self.subTest(status=status):
                response, request = await self.invoke(
                    self.client.submit_query,
                    lambda _request: httpx.Response(status, json={"controlled_status": status}),
                    "How many products?",
                )
                self.assertEqual(request, ("POST", "/api/chat"))
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json(), {"controlled_status": status})


if __name__ == "__main__":
    unittest.main(verbosity=2)
