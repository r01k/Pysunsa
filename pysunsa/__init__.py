

import aiohttp
import json
import logging
import re
from urllib.parse import quote

from yarl import URL

from .exceptions import PysunsaError

_LOGGER = logging.getLogger(__name__)

RESPONSE_STATUS = "status"
RESPONSE_STATUSTEXT = "statustext"
RESPONSE_ERRORSTATUS = "Error"
POSITION = "position"
OPEN_POSITION = 0
CLOSED_POSITION = 100
VERTICAL = "Vertical"
HORIZONTAL = "Horizontal"
# TODO Check movements for horizontal blinds
UP = "Up"
DOWN = "Down"
RIGHT = "Right"
LEFT = "Left"
GET = "get"
POST = "put"
TYPE_MOVEMENT_MAP = {
    VERTICAL: (RIGHT, LEFT),
    HORIZONTAL: (UP, DOWN)
}


class Pysunsa:
    """Sunsa REST API client"""

    def __init__(self, session, userid: int, apikey: str):
        self._rh = _RequestsHandler(session, userid, apikey)

    async def get_devices(self) -> dict:
        result = await self._send_command(GET, "devices")
        if not isinstance(result, dict) or "devices" not in result:
            raise PysunsaError(None, "The response has no list of devices")
        return result["devices"]

    async def update_device(self, device_id, position: int) -> int | None:
        """
        Set the blinds position. Return the position that the API accepted, which it can
        round, or None if the response does not include it.
        :param int device_id:
        :param int position: The position of the blinds, can be increments of 10 \
        from -100 to 100, where 0 is open, -100 is closed in one direction and 100 is \
        closed in the other direction.
        """
        result = await self._send_command(
            request=POST,
            api_method=f"devices/{device_id}",
            position=position
        )
        device = result.get("device") if isinstance(result, dict) else None
        accepted = device.get(POSITION) if isinstance(device, dict) else None
        return accepted if isinstance(accepted, int) else None

    async def _send_command(self, request, api_method, **data):
        """
        Send a request and return the JSON of the response. The API is not documented,
        so any JSON is accepted here, and only the caller knows what it needs.
        """
        data = await self._rh.query(request=request, method=api_method, data=data)
        if isinstance(data, dict) and data.get(RESPONSE_STATUS) == RESPONSE_ERRORSTATUS:
            raise PysunsaError(
                RESPONSE_ERRORSTATUS,
                self._rh.redact(data.get(RESPONSE_STATUSTEXT))
            )
        return data

    async def get_device_info(self, device_id) -> dict:
        for device in await self.get_devices():
            if device["idDevice"] == device_id:
                return device


class _RequestsHandler:
    """Internal class to handle Sunsa API requests"""

    REDACTED = "**REDACTED**"

    def __init__(self, session: aiohttp.ClientSession, userid, apikey):
        self.headers = {"Accept": "application/json"}
        self.params = {"publicApiKey": apikey}
        self.session = session
        self.userid = userid
        self._secrets = self._compile_secrets()

    def _compile_secrets(self) -> re.Pattern:
        """Return a pattern that matches the API key and the user id in any text."""
        patterns = [re.escape(form) for form in self._apikey_forms()]
        # The API key as part of a URL, whichever way it is encoded there
        for equals in ("=", "%3D"):
            patterns.append(rf"(?<=publicApiKey{equals})[^&\s\"'<>]+")
        # The user id is a number, so it must not match inside a longer one. Digits of
        # an escape sequence in front of it do not count as part of a number.
        start = r"(?:(?<!\d)|(?<=%[0-9A-F]{2})|(?<=\\u[0-9A-F]{4}))"
        patterns.append(rf"{start}{re.escape(str(self.userid))}(?!\d)")
        return re.compile("|".join(patterns), re.IGNORECASE)

    def _apikey_forms(self) -> list[str]:
        """Return the API key as plain text, in JSON and in a URL, longest first."""
        apikey = str(self.params["publicApiKey"]).strip()
        if not apikey:
            return []
        forms = {
            apikey,
            json.dumps(apikey)[1:-1],
            quote(apikey, safe=""),
            URL.build(query={"key": apikey}).raw_query_string.removeprefix("key="),
        }
        return sorted(forms, key=len, reverse=True)

    def redact(self, text) -> str:
        """
        Return the text without the API key and the user id. Everything that is logged
        or raised and that comes from a request or a response has to pass through here.
        """
        return self._secrets.sub(self.REDACTED, str(text))

    async def query(self, request: str, method: str, params=None, data=None):
        """
        :param str request: The HTTP request type: 'get', 'put'.
        :param str method: Sunsa API method name.
        :param dict params: Method parameters. The 'publicApiKey' parameter is set \
        automatically.
        :param dict data: Data required (request JSON).
        """
        url = f"https://sunsahomes.com/api/public/{self.userid}/{method}"
        if params is None:
            params = dict()
        params.update(self.params)
        kwargs = {
            "url": url,
            "params": params,
            "headers": self.headers,
        }
        if request == POST:
            kwargs["json"] = data

        session_method = getattr(self.session, request)

        _LOGGER.debug("Sending %s request against \"%s\" endpoint",
                      request.upper(), method)
        if request == POST:
            _LOGGER.debug("Data: %s", self.redact(json.dumps(data)))
        try:
            async with session_method(**kwargs) as response:
                return await self._read(response)
        except (aiohttp.ClientError, ValueError) as error:
            # ValueError is a response that is not JSON. The text of these errors can
            # include the URL, and with it the API key.
            failure = PysunsaError(
                getattr(error, "status", None),
                self.redact(f"{type(error).__name__}: {error}")
            )
        # Raised out here so that it does not refer to the original error, which would
        # show up in a logged traceback.
        raise failure

    async def _read(self, response: aiohttp.ClientResponse):
        """Return the JSON of a response, or raise PysunsaError if it is an error."""
        if response.status != 200:
            _LOGGER.warning(
                "Error response from Sunsa API: %s",
                response.status
            )
            text = await response.text(errors="replace")
            raise PysunsaError(response.status, self.redact(text))

        # The API also sends JSON as text/html, so accept any content type
        data = await response.json(content_type=None)
        _LOGGER.debug("Response: %s", self.redact(json.dumps(data)))
        return data
