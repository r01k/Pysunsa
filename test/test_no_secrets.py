"""Check that the API key and the user id never reach a log or an exception."""

import asyncio
import json
import logging
import traceback
import unittest
from unittest.mock import patch
from urllib.parse import quote

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from yarl import URL

from pysunsa import Pysunsa
from pysunsa.exceptions import PysunsaError

APIKEY = "se/cret+k\"ey =42"
USERID = 987123
DEVICES = {"devices": [{"idDevice": 5, "name": "Office", "position": 40}]}


class ChainingResponse(aiohttp.ClientResponse):
    """Fail on invalid JSON like Home Assistant's session, which keeps the context."""

    async def json(self, *args, **kwargs):
        return await super().json(*args, loads=self._loads, **kwargs)

    @staticmethod
    def _loads(text: str):
        try:
            return json.loads(text)
        except ValueError:
            failure = ValueError("invalid JSON")
        raise failure


class LocalSession:
    """Send the requests to a local server instead of the Sunsa API."""

    def __init__(self, session: aiohttp.ClientSession, server: TestServer):
        self.session = session
        self.root = server.make_url("/")

    def _local_url(self, url: str) -> URL:
        return self.root.with_path(URL(url).path)

    def get(self, url, **kwargs):
        return self.session.get(self._local_url(url), **kwargs)

    def put(self, url, **kwargs):
        return self.session.put(self._local_url(url), **kwargs)


class NoSecretsTest(unittest.IsolatedAsyncioTestCase):
    """Run requests that succeed and fail, and search all output for secrets."""

    async def asyncSetUp(self):
        self.answer = None
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self._handle)
        self.server = TestServer(app)
        # The server's own access log would show the requests
        await self.server.start_server(access_log=None)
        self.addAsyncCleanup(self.server.close)
        self.session = aiohttp.ClientSession(response_class=ChainingResponse)
        self.addAsyncCleanup(self.session.close)
        self.sunsa = Pysunsa(LocalSession(self.session, self.server), USERID, APIKEY)

    async def _handle(self, request: web.Request) -> web.Response:
        self.assertEqual(request.query["publicApiKey"], APIKEY)
        self.assertIn(str(USERID), request.path)
        return self.answer(request)

    async def _run(self, call) -> tuple[str, Exception | None]:
        """Return everything that was logged, with the traceback of any error."""
        error = None
        with self.assertLogs(level=logging.DEBUG) as logs:
            try:
                await call
            except Exception as err:  # pylint: disable=broad-except
                error = err
        output = "\n".join(logs.output)
        if error is not None:
            output += "".join(traceback.format_exception(error))
            output += repr(error) + str(error.args)
        return output, error

    def _assert_clean(self, output: str) -> None:
        forms = (
            APIKEY,
            json.dumps(APIKEY)[1:-1],
            quote(APIKEY, safe=""),
            str(URL.build(query={"k": APIKEY})).removeprefix("?k="),
            str(USERID),
        )
        for form in forms:
            self.assertNotIn(form, output)

    async def test_success(self):
        self.answer = lambda request: web.json_response(DEVICES)
        output, error = await self._run(self.sunsa.get_devices())
        self.assertIsNone(error)
        self._assert_clean(output)
        self.assertIn("Office", output)

    async def test_update(self):
        self.answer = lambda request: web.json_response({})
        output, error = await self._run(self.sunsa.update_device(5, -30))
        self.assertIsNone(error)
        self._assert_clean(output)
        self.assertIn("-30", output)

    async def test_data_is_returned_unchanged(self):
        devices = [{"idDevice": USERID, "name": APIKEY}]
        self.answer = lambda request: web.json_response({"devices": devices})
        with self.assertLogs(level=logging.DEBUG) as logs:
            self.assertEqual(await self.sunsa.get_devices(), devices)
        self._assert_clean("\n".join(logs.output))

    async def test_http_error_repeats_request(self):
        self.answer = lambda request: web.Response(
            status=401, text=f"{request.url} {APIKEY}"
        )
        output, error = await self._run(self.sunsa.get_devices())
        self.assertIsInstance(error, PysunsaError)
        self.assertEqual(error.status_code, 401)
        self._assert_clean(output)

    async def test_api_error_repeats_request(self):
        self.answer = lambda request: web.json_response(
            {"status": "Error", "statustext": f"{APIKEY} of {USERID} is wrong"}
        )
        output, error = await self._run(self.sunsa.get_devices())
        self.assertIsInstance(error, PysunsaError)
        self._assert_clean(output)

    async def test_response_is_not_json(self):
        for content_type in ("text/html", "text/plain", "application/json"):
            for body in (b"<html>maintenance</html>", b"\xff\xfe\xfa"):
                with self.subTest(content_type=content_type, body=body):
                    self.answer = lambda request: web.Response(
                        body=body, content_type=content_type, charset="utf-8"
                    )
                    output, error = await self._run(self.sunsa.get_devices())
                    self.assertIsInstance(error, PysunsaError)
                    self.assertIsNone(error.__context__)
                    self._assert_clean(output)

    async def test_response_has_no_devices(self):
        for content_type in ("text/html", "text/plain", "application/json"):
            for body in (b"", b"5", b"[]", b"{}"):
                with self.subTest(content_type=content_type, body=body):
                    self.answer = lambda request: web.Response(
                        body=body, content_type=content_type
                    )
                    output, error = await self._run(self.sunsa.get_devices())
                    self.assertIsInstance(error, PysunsaError)
                    self._assert_clean(output)

    async def test_any_json_answer_to_a_move_is_accepted(self):
        for content_type in ("text/html", "text/plain", "application/json"):
            for body in (b"", b"null", b"5", b'"Success"', b"[]", b"{}"):
                with self.subTest(content_type=content_type, body=body):
                    self.answer = lambda request: web.Response(
                        body=body, content_type=content_type
                    )
                    output, error = await self._run(self.sunsa.update_device(5, 30))
                    self.assertIsNone(error)
                    self._assert_clean(output)

    async def test_unreadable_error_keeps_its_status(self):
        self.answer = lambda request: web.Response(
            status=401, body=b"\xff bad", content_type="text/plain", charset="utf-8"
        )
        _, error = await self._run(self.sunsa.get_devices())
        self.assertIsInstance(error, PysunsaError)
        self.assertEqual(error.status_code, 401)

    async def test_json_as_html(self):
        self.answer = lambda request: web.json_response(
            DEVICES, content_type="text/html"
        )
        self.assertEqual(await self.sunsa.get_devices(), DEVICES["devices"])

    async def test_secrets_next_to_other_text(self):
        encoded_apikey = quote(APIKEY, safe="")
        texts = (
            f"publicApiKey={APIKEY} end",
            f"PublicApiKey%3D{encoded_apikey} end",
            f"user_{USERID} u{USERID}x",
            f"%2Fpublic%2F{USERID}%2Fdevices %20{USERID}",
            json.dumps(f"a\n{USERID} \u2019{USERID} {APIKEY}"),
        )
        for text in texts:
            with self.subTest(text=text):
                self.answer = lambda request: web.Response(status=500, text=text)
                output, _ = await self._run(self.sunsa.get_devices())
                self._assert_clean(output)

    async def test_longer_number_is_kept(self):
        self.answer = lambda request: web.Response(status=500, text=f"1{USERID}2")
        _, error = await self._run(self.sunsa.get_devices())
        self.assertEqual(error.status, f"1{USERID}2")

    async def test_redirect_loop(self):
        self.answer = lambda request: web.Response(
            status=302, headers={"Location": str(request.url)}
        )
        output, error = await self._run(self.sunsa.get_devices())
        self.assertIsInstance(error, PysunsaError)
        self._assert_clean(output)

    async def test_connection_timeout(self):
        with patch.object(
            self.session.connector, "connect", side_effect=asyncio.TimeoutError
        ):
            output, error = await self._run(self.sunsa.get_devices())
        self.assertIsInstance(error, PysunsaError)
        self._assert_clean(output)

    async def test_server_unreachable(self):
        await self.server.close()
        output, error = await self._run(self.sunsa.get_devices())
        self.assertIsInstance(error, PysunsaError)
        self._assert_clean(output)


if __name__ == "__main__":
    unittest.main()
