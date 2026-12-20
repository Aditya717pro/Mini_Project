import asyncio


def selector_loop_factory() -> asyncio.AbstractEventLoop:
    """Create a ``SelectorEventLoop`` for uvicorn on every platform.

    Uvicorn's default Windows loop is ``ProactorEventLoop``. A dropped
    ``AcceptEx`` during rapid follow-up requests after an upload can raise
    ``OSError [WinError 64]`` and stop the server from accepting connections.
    The selector loop does not use ``AcceptEx``, so upload follow-up status
    requests can no longer take down the API listener.
    """

    return asyncio.SelectorEventLoop()
