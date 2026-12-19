"""HTTP calls whose errors never carry the URL.

Telegram, GREEN-API and Bitrix24 put secrets into the URL path. httpx error messages include the
full URL, so logging such an error would write the token to the logs. These helpers raise APIError
with only the service name and the status code instead.
"""
import httpx


class APIError(Exception):
    def __init__(self, service: str, status_code: int | None = None, detail: str = ""):
        self.service = service
        self.status_code = status_code
        message = f"{service}: HTTP {status_code}" if status_code else f"{service}: request failed"
        super().__init__(f"{message} ({detail})" if detail else message)


def check(response: httpx.Response, service: str) -> httpx.Response:
    if response.is_error:
        raise APIError(service, response.status_code)
    return response


def request(service: str, send, *args, **kwargs) -> httpx.Response:
    """Call send (httpx.post, client.post, ...) and turn any failure into an APIError without the URL."""
    try:
        response = send(*args, **kwargs)
    except httpx.HTTPError as error:
        raise APIError(service, detail=type(error).__name__) from None
    return check(response, service)


def post(service: str, url: str, **kwargs) -> httpx.Response:
    return request(service, httpx.post, url, **kwargs)
