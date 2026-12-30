"""Basic checks of the requests that are sent and of what is returned."""

import unittest

from pysunsa import Pysunsa

APIKEY = "made-up-key"
USERID = 1234
URL = f"https://sunsahomes.com/api/public/{USERID}/devices"
DEVICES = [
    {"idDevice": 11, "name": "Office", "position": 0},
    {"idDevice": 22, "name": "Den", "position": 100},
]


class StubResponse:
    """A successful response with a fixed JSON body."""

    status = 200

    def __init__(self, body):
        self.body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *error):
        return False

    async def json(self, **kwargs):
        return self.body


class StubSession:
    """Record the requests and answer each one with the same body."""

    def __init__(self):
        self.body = None
        self.requests = []

    def get(self, url, **kwargs):
        return self._answer("get", url, kwargs)

    def put(self, url, **kwargs):
        return self._answer("put", url, kwargs)

    def _answer(self, method, url, kwargs):
        self.requests.append((method, url, kwargs))
        return StubResponse(self.body)


class ApiTest(unittest.IsolatedAsyncioTestCase):
    """Check the client against a session that sends nothing."""

    def setUp(self):
        self.session = StubSession()
        self.sunsa = Pysunsa(self.session, USERID, APIKEY)

    def _assert_request(self, method: str, url: str) -> dict:
        """Check that exactly this request was sent, and return its other arguments."""
        self.assertEqual(len(self.session.requests), 1)
        sent_method, sent_url, kwargs = self.session.requests[0]
        self.assertEqual(sent_method, method)
        self.assertEqual(sent_url, url)
        self.assertEqual(kwargs["params"], {"publicApiKey": APIKEY})
        return kwargs

    async def test_get_devices(self):
        self.session.body = {"devices": DEVICES, "deviceCount": 2}
        self.assertEqual(await self.sunsa.get_devices(), DEVICES)
        self._assert_request("get", URL)

    async def test_get_device_info(self):
        self.session.body = {"devices": DEVICES, "deviceCount": 2}
        self.assertEqual(await self.sunsa.get_device_info(22), DEVICES[1])
        self.assertIsNone(await self.sunsa.get_device_info(33))

    async def test_update_device_returns_accepted_position(self):
        self.session.body = {"device": {"idDevice": 11, "position": 50}}
        self.assertEqual(await self.sunsa.update_device(11, 45), 50)
        kwargs = self._assert_request("put", f"{URL}/11")
        self.assertEqual(kwargs["json"], {"position": 45})

    async def test_update_device_without_usable_position(self):
        for body in ({}, {"device": {}}, {"device": {"position": "50"}}):
            with self.subTest(body=body):
                self.session.body = body
                self.assertIsNone(await self.sunsa.update_device(11, 45))


if __name__ == "__main__":
    unittest.main()
