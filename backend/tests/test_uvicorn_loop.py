import asyncio

from app.uvicorn_loop import selector_loop_factory


def test_selector_loop_factory_uses_selector_event_loop() -> None:
    loop = selector_loop_factory()
    try:
        assert isinstance(loop, asyncio.SelectorEventLoop)
    finally:
        loop.close()
