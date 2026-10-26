import asyncio
from collections.abc import AsyncGenerator, Callable, Generator
import contextlib
import logging
import socket
import threading
import time as ttime
from typing import cast

import pytest
import uvicorn

from satellite.client.client import AsyncClient, SyncClient
from satellite.client.watchers import ConsoleWatcher, StatusWatcher, WatchMethod
from satellite.server.console import get_global_log_centralizer
from satellite.server.queue_manager import QueueManager

from .asgi_transport_with_streaming import ASGIStreamingTransport


def with_timeout(func: Callable[..., bool], timeout: float = 1.0, poll_time: float = 0.05):
    _initial_time = ttime.time()

    while not func():
        assert ttime.time() - _initial_time < timeout

        ttime.sleep(poll_time)


@pytest.fixture(autouse=True, scope="session")
def configure_client_logging():
    logger = logging.getLogger("satellite.client")
    logger.setLevel(logging.DEBUG)

    yield


@pytest.fixture(autouse=True)
def reduce_ws_ping_frequency():
    _old_ping_interval = QueueManager.WEBSOCKET_PING_INTERVAL
    QueueManager.WEBSOCKET_PING_INTERVAL = 0.150

    try:
        yield
    finally:
        QueueManager.WEBSOCKET_PING_INTERVAL = _old_ping_interval


@pytest.fixture
async def async_client(monkeypatch, data_path) -> AsyncClient:
    config_path = str(data_path / "startup" / "config.yaml")
    monkeypatch.setenv("QSERVER_CONFIG", config_path)

    from satellite.server.main import _create_app

    app = _create_app()

    return AsyncClient("http://test", transport=ASGIStreamingTransport(app=app))


@pytest.fixture
def sync_client(monkeypatch, data_path) -> SyncClient:
    config_path = str(data_path / "startup" / "config.yaml")
    monkeypatch.setenv("QSERVER_CONFIG", config_path)

    from satellite.server.main import _create_app

    app = _create_app()

    return SyncClient("http://test", transport=ASGIStreamingTransport(app=app))


@contextlib.contextmanager
def app_in_separate_thread(app):
    server = None
    port = None

    async def _start_server():
        nonlocal server
        nonlocal port

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as _socket:
            _socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            _socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            _socket.bind(("localhost", 0))

            config = uvicorn.Config(app)
            server = uvicorn.Server(config)

            port = _socket.getsockname()[1]

            await server.serve(sockets=[_socket])

    _loop = asyncio.new_event_loop()
    _task = _loop.create_task(_start_server(), name="Threaded App - Serve")

    _thread = threading.Thread(target=_loop.run_until_complete, args=(_task,))
    _thread.start()

    try:
        while port is None or not cast(uvicorn.Server, server).started:
            ttime.sleep(0.05)

        yield port
    finally:
        assert server is not None
        server.should_exit = True

        _thread.join(timeout=5.0)
        assert not _thread.is_alive()

        _loop.close()


@pytest.fixture
async def async_polling_status_watcher(async_client) -> AsyncGenerator[tuple[AsyncClient, StatusWatcher]]:
    _watcher = StatusWatcher.for_client(async_client, WatchMethod.POLLING, polling_time=0.1)

    _watcher.start()
    yield async_client, _watcher
    assert _watcher.stop()


@pytest.fixture
async def async_sse_status_watcher(async_client) -> AsyncGenerator[tuple[AsyncClient, StatusWatcher]]:
    _watcher = StatusWatcher.for_client(async_client, WatchMethod.SERVER_SENT_EVENTS)

    _watcher.start()
    yield async_client, _watcher
    assert _watcher.stop()


@pytest.fixture
async def async_websocket_status_watcher(monkeypatch, data_path) -> AsyncGenerator[tuple[AsyncClient, StatusWatcher]]:
    config_path = str(data_path / "startup" / "config.yaml")
    monkeypatch.setenv("QSERVER_CONFIG", config_path)

    from satellite.server.main import _create_app

    app = _create_app()

    with app_in_separate_thread(app) as port:
        async_client = AsyncClient(f"http://localhost:{port}")
        _watcher = StatusWatcher.for_client(async_client, WatchMethod.WEBSOCKET)

        _watcher.start()
        yield async_client, _watcher
        assert _watcher.stop()


@pytest.fixture(params=[async_polling_status_watcher, async_sse_status_watcher, async_websocket_status_watcher])
def async_status_watcher(request):
    yield request.getfixturevalue(request.param.__name__)


async def test_async_status_watcher(async_status_watcher: tuple[AsyncClient, StatusWatcher]):
    client, watcher = async_status_watcher

    received_status = []

    def on_new_status(new_status):
        nonlocal received_status

        received_status.append(new_status)

    watcher.add_callback(on_new_status, call_now=True)

    with_timeout(lambda: len(received_status) == 1, timeout=2.5)

    current_status = await client.status()
    assert str(current_status.status_uid) == received_status[0]["status_uid"]

    response = await client.post("/status/update_uid")
    assert response.status_code == 200

    with_timeout(lambda: len(received_status) == 2, timeout=2.5)

    current_status = await client.status()
    assert str(current_status.status_uid) != received_status[0]["status_uid"]
    assert str(current_status.status_uid) == received_status[1]["status_uid"]


@pytest.fixture
def sync_polling_status_watcher(sync_client) -> Generator[tuple[SyncClient, StatusWatcher]]:
    _watcher = StatusWatcher.for_client(sync_client, WatchMethod.POLLING, polling_time=0.1)

    _watcher.start()
    yield sync_client, _watcher
    assert _watcher.stop()


@pytest.fixture
def sync_sse_status_watcher(sync_client) -> Generator[tuple[SyncClient, StatusWatcher]]:
    _watcher = StatusWatcher.for_client(sync_client, WatchMethod.SERVER_SENT_EVENTS)

    _watcher.start()
    yield sync_client, _watcher
    assert _watcher.stop()


@pytest.fixture
def sync_websocket_status_watcher(monkeypatch, data_path) -> Generator[tuple[SyncClient, StatusWatcher]]:
    config_path = str(data_path / "startup" / "config.yaml")
    monkeypatch.setenv("QSERVER_CONFIG", config_path)

    from satellite.server.main import _create_app

    app = _create_app()

    with app_in_separate_thread(app) as port:
        sync_client = SyncClient(f"http://localhost:{port}")
        _watcher = StatusWatcher.for_client(sync_client, WatchMethod.WEBSOCKET)

        _watcher.start()
        yield sync_client, _watcher
        assert _watcher.stop()


@pytest.fixture(params=[sync_polling_status_watcher, sync_sse_status_watcher, sync_websocket_status_watcher])
def sync_status_watcher(request):
    yield request.getfixturevalue(request.param.__name__)


def test_sync_status_watcher(sync_status_watcher: tuple[SyncClient, StatusWatcher]):
    client, watcher = sync_status_watcher

    received_status = []

    def on_new_status(new_status):
        nonlocal received_status

        received_status.append(new_status)

    watcher.add_callback(on_new_status, call_now=True)

    with_timeout(lambda: len(received_status) == 1, timeout=2.5)

    current_status = client.status()
    assert str(current_status.status_uid) == received_status[0]["status_uid"]

    response = client.post_implementation("/status/update_uid")
    assert response.status_code == 200

    with_timeout(lambda: len(received_status) == 2, timeout=2.5)

    current_status = client.status()
    assert str(current_status.status_uid) != received_status[0]["status_uid"]
    assert str(current_status.status_uid) == received_status[1]["status_uid"]


@pytest.fixture
async def async_polling_console_watcher(async_client) -> AsyncGenerator[tuple[AsyncClient, ConsoleWatcher]]:
    _watcher = ConsoleWatcher.for_client(async_client, WatchMethod.POLLING, polling_time=0.1)

    _watcher.start()
    yield async_client, _watcher
    _watcher.stop()


@pytest.fixture
async def async_sse_console_watcher(async_client) -> AsyncGenerator[tuple[AsyncClient, ConsoleWatcher]]:
    _watcher = ConsoleWatcher.for_client(async_client, WatchMethod.SERVER_SENT_EVENTS)

    _watcher.start()
    yield async_client, _watcher
    _watcher.stop()


@pytest.fixture
async def async_websocket_console_watcher(monkeypatch, data_path) -> AsyncGenerator[tuple[AsyncClient, ConsoleWatcher]]:
    config_path = str(data_path / "startup" / "config.yaml")
    monkeypatch.setenv("QSERVER_CONFIG", config_path)

    from satellite.server.main import _create_app

    app = _create_app()

    with app_in_separate_thread(app) as port:
        async_client = AsyncClient(f"http://localhost:{port}")
        _watcher = ConsoleWatcher.for_client(async_client, WatchMethod.WEBSOCKET)

        _watcher.start()
        yield async_client, _watcher
        _watcher.stop()


@pytest.fixture(params=[async_polling_console_watcher, async_sse_console_watcher, async_websocket_console_watcher])
def async_console_watcher(request):
    yield request.getfixturevalue(request.param.__name__)


async def test_async_console_watcher(async_console_watcher: tuple[AsyncClient, ConsoleWatcher]):
    client, watcher = async_console_watcher

    received_console_output = []

    def on_new_console(new_console):
        nonlocal received_console_output

        received_console_output.append(new_console)

    watcher.add_callback(on_new_console, call_now=True)

    with_timeout(lambda: len(received_console_output) == 1, timeout=2.5)

    current_console_uid = await client.console_output_uid()
    assert str(current_console_uid.uid) == received_console_output[0]["last_msg_uid"]

    log_centralizer = get_global_log_centralizer()
    logger = logging.getLogger("satellite.test")
    log_centralizer.add_handler_to_logger("queue", logger)

    logger.info("New console line!")

    with_timeout(lambda: len(received_console_output) == 2, timeout=2.5)

    current_console_uid = await client.console_output_uid()
    assert str(current_console_uid.uid) != received_console_output[0]["last_msg_uid"]
    assert str(current_console_uid.uid) == received_console_output[1]["last_msg_uid"]


@pytest.fixture
def sync_polling_console_watcher(sync_client) -> Generator[tuple[SyncClient, ConsoleWatcher]]:
    _watcher = ConsoleWatcher.for_client(sync_client, WatchMethod.POLLING, polling_time=0.1)

    _watcher.start()
    yield sync_client, _watcher
    _watcher.stop()


@pytest.fixture
def sync_sse_console_watcher(sync_client) -> Generator[tuple[SyncClient, ConsoleWatcher]]:
    _watcher = ConsoleWatcher.for_client(sync_client, WatchMethod.SERVER_SENT_EVENTS)

    _watcher.start()
    yield sync_client, _watcher
    _watcher.stop()


@pytest.fixture
def sync_websocket_console_watcher(monkeypatch, data_path) -> Generator[tuple[SyncClient, ConsoleWatcher]]:
    config_path = str(data_path / "startup" / "config.yaml")
    monkeypatch.setenv("QSERVER_CONFIG", config_path)

    from satellite.server.main import _create_app

    app = _create_app()

    with app_in_separate_thread(app) as port:
        sync_client = SyncClient(f"http://localhost:{port}")
        _watcher = ConsoleWatcher.for_client(sync_client, WatchMethod.WEBSOCKET)

        _watcher.start()
        yield sync_client, _watcher
        _watcher.stop()


@pytest.fixture(params=[sync_polling_console_watcher, sync_sse_console_watcher, sync_websocket_console_watcher])
def sync_console_watcher(request):
    yield request.getfixturevalue(request.param.__name__)


def test_sync_console_watcher(sync_console_watcher: tuple[SyncClient, ConsoleWatcher]):
    client, watcher = sync_console_watcher

    received_console_output = []

    def on_new_console(new_console):
        nonlocal received_console_output

        received_console_output.append(new_console)

    watcher.add_callback(on_new_console, call_now=True)

    with_timeout(lambda: len(received_console_output) == 1, timeout=2.5)

    current_console_uid = client.console_output_uid()
    assert str(current_console_uid.uid) == received_console_output[0]["last_msg_uid"]

    log_centralizer = get_global_log_centralizer()
    logger = logging.getLogger("satellite.test")
    log_centralizer.add_handler_to_logger("queue", logger)

    logger.info("New console line!")

    with_timeout(lambda: len(received_console_output) == 2, timeout=2.5)

    current_console_uid = client.console_output_uid()
    assert str(current_console_uid.uid) != received_console_output[0]["last_msg_uid"]
    assert str(current_console_uid.uid) == received_console_output[1]["last_msg_uid"]
