"""Ask search engines to leave every response out of their results.

A plain ASGI class on purpose. Starlette's ``@app.middleware("http")`` ends
a response normally even when the route inside it failed part way, so a
stream that was cut short would look whole to the client (RFC 9112 8).
"""

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_NO_INDEX = (b"x-robots-tag", b"noindex, nofollow")


class NoIndexMiddleware:
    """Add ``X-Robots-Tag`` to every HTTP response."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap ``app``."""
        self.app = app

    async def __call__(
        self, scope: Scope, receive: Receive, send: Send
    ) -> None:
        """Add the header as one response starts."""

        async def wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [*message.get("headers", []), _NO_INDEX]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, wrapped)
