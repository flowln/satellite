import asyncio
import logging
from multiprocessing import Process
import os
import signal

import pytest

from satellite.server.environment import HealthCheckStatus, HealthStatus
from satellite.server.ipc import (
    IPCCommunicationPair,
    create_server_from_event_loop,
    create_streams_from_event_loop,
)

ReceiverType = tuple[
    asyncio.AbstractEventLoop,
    asyncio.Server,
    asyncio.StreamReader,
    asyncio.StreamWriter,
]
ClientType = tuple[asyncio.AbstractEventLoop, asyncio.StreamReader, asyncio.StreamWriter]


def _configure_logger(source: str):
    logger = logging.getLogger("satellite.server.ipc")
    logger.handlers.clear()

    handler = logging.StreamHandler()
    formatter = logging.Formatter(f"[%(asctime)s %(levelname)s - {source}] %(message)s")
    handler.setFormatter(formatter)

    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)


def ping_client_process_code(server_port: int):
    _configure_logger("SUBPROCESS")

    loop = asyncio.new_event_loop()

    async def _inner():
        _loop, reader, writer = await create_streams_from_event_loop("localhost", server_port)
        _loop.add_signal_handler(signal.SIGINT, lambda: asyncio.run_coroutine_threadsafe(_pair.close(), loop))

        _pair = IPCCommunicationPair(reader, writer, loop=_loop)
        _pair.start_background_reader()

        while True:
            try:
                message = await _pair.read_message(timeout=0.2)
                if message is None:
                    break

                await _pair.send_message(message)
            except KeyboardInterrupt:
                break

    try:
        loop.run_until_complete(_inner())
    finally:
        loop.close()


@pytest.fixture
def client():
    _configure_logger("MAIN")

    loop = asyncio.new_event_loop()

    connected_reader: asyncio.StreamReader | None = None
    connected_writer: asyncio.StreamWriter | None = None

    async def create_server():
        async def on_connection(reader, writer):
            nonlocal connected_reader, connected_writer

            connected_reader = reader
            connected_writer = writer

            _loop = asyncio.get_running_loop()
            _loop.stop()

        connection_loop, server = await create_server_from_event_loop(
            on_connection, allowed_hosts=["localhost"], port=0
        )

        return connection_loop, server

    connection_loop, server = loop.run_until_complete(create_server())

    server_port = server.sockets[0].getsockname()[1]
    client_proc = Process(target=ping_client_process_code, args=(server_port,))
    client_proc.start()

    connection_loop.run_forever()

    assert connected_reader is not None
    assert connected_writer is not None

    _pair = IPCCommunicationPair(connected_reader, connected_writer, loop=connection_loop)
    _pair.start_background_reader()

    try:
        yield _pair
    finally:
        assert client_proc.pid is not None
        assert client_proc.is_alive(), client_proc.exitcode

        os.kill(client_proc.pid, signal.SIGINT)

        client_proc.join(2.0)
        assert not client_proc.is_alive()
        client_proc.close()

        server.close()
        loop.close()


@pytest.mark.parametrize(
    ("sent_message",),
    (
        ["123"],
        [{"complex": "object", 123: 456}],
        [HealthCheckStatus(HealthStatus.Idle)],
    ),
)
async def test_simple_exchange(client: IPCCommunicationPair, sent_message):
    await client.send_message(sent_message)

    recv_message = await client.read_message(timeout=2.0)

    assert recv_message == sent_message

    await client.close()
