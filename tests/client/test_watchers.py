from collections.abc import AsyncGenerator, Callable, Generator
import logging
import time as ttime
import weakref

import pytest

from satellite.client.client import AsyncClient, SyncClient
from satellite.client.watchers import ConsoleWatcher, StatusWatcher, WatchMethod
from satellite.server.console import get_global_log_centralizer

from .asgi_transport_with_streaming import ASGIStreamingTransport


def with_timeout(func: Callable[..., bool], timeout: float = 1.0, poll_time: float = 0.01):
    _initial_time = ttime.time()

    while not func():
        assert ttime.time() - _initial_time < timeout

        ttime.sleep(poll_time)


@pytest.fixture(autouse=True, scope="session")
def configure_client_logging():
    logger = logging.getLogger("satellite.client")
    logger.setLevel(logging.DEBUG)

    yield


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


@pytest.fixture
async def async_polling_status_watcher(async_client) -> AsyncGenerator[tuple[AsyncClient, StatusWatcher]]:
    _watcher = StatusWatcher(weakref.ref(async_client), WatchMethod.POLLING, polling_time=0.1)

    _watcher.start()
    yield async_client, _watcher
    _watcher.stop()


@pytest.fixture
async def async_sse_status_watcher(async_client) -> AsyncGenerator[tuple[AsyncClient, StatusWatcher]]:
    _watcher = StatusWatcher(weakref.ref(async_client), WatchMethod.SERVER_SENT_EVENTS)

    _watcher.start()
    yield async_client, _watcher
    _watcher.stop()


@pytest.fixture(params=[async_polling_status_watcher, async_sse_status_watcher])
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
    _watcher = StatusWatcher(weakref.ref(sync_client), WatchMethod.POLLING, polling_time=0.1)

    _watcher.start()
    yield sync_client, _watcher
    _watcher.stop()


@pytest.fixture
def sync_sse_status_watcher(sync_client) -> Generator[tuple[SyncClient, StatusWatcher]]:
    _watcher = StatusWatcher(weakref.ref(sync_client), WatchMethod.SERVER_SENT_EVENTS)

    _watcher.start()
    yield sync_client, _watcher
    _watcher.stop()


@pytest.fixture(params=[sync_polling_status_watcher, sync_sse_status_watcher])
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
    _watcher = ConsoleWatcher(weakref.ref(async_client), WatchMethod.POLLING, polling_time=0.1)

    _watcher.start()
    yield async_client, _watcher
    _watcher.stop()


@pytest.fixture
async def async_sse_console_watcher(async_client) -> AsyncGenerator[tuple[AsyncClient, ConsoleWatcher]]:
    _watcher = ConsoleWatcher(weakref.ref(async_client), WatchMethod.SERVER_SENT_EVENTS)

    _watcher.start()
    yield async_client, _watcher
    _watcher.stop()


@pytest.fixture(params=[async_polling_console_watcher, async_sse_console_watcher])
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
    _watcher = ConsoleWatcher(weakref.ref(sync_client), WatchMethod.POLLING, polling_time=0.1)

    _watcher.start()
    yield sync_client, _watcher
    _watcher.stop()


@pytest.fixture
def sync_sse_console_watcher(sync_client) -> Generator[tuple[SyncClient, ConsoleWatcher]]:
    _watcher = ConsoleWatcher(weakref.ref(sync_client), WatchMethod.SERVER_SENT_EVENTS)

    _watcher.start()
    yield sync_client, _watcher
    _watcher.stop()


@pytest.fixture(params=[sync_polling_console_watcher, sync_sse_console_watcher])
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
