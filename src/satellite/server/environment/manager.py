import asyncio
import atexit
from collections import defaultdict
from collections.abc import Callable, Coroutine
from contextlib import asynccontextmanager
from enum import Enum, auto
import logging
import os
import subprocess
import time as ttime
from typing import Any, Literal

from satellite.models import create_uuid
from satellite.server.environment import CloseEnvironment, CloseEnvironmentResult

from ..console import create_standard_stream_rerouters
from ..ipc import IPCCommunicationPair, create_server_from_event_loop

logger = logging.getLogger("satellite.server.environment.manager")


class EnvironmentType(Enum):
    """Type of environment to connect to / create."""

    SUBPROCESS = auto()


type EnvironmentState = Literal["initializing", "idle", "pausing", "paused", "closing", "closed", "running"]


class EnvironmentManager:
    """Manager for environment lifetimes and communication."""

    def __init__(self, environment_type: EnvironmentType):
        self._environment_type = environment_type

        self._environment_process_handle: subprocess.Popen | None = None
        self._environment_conn_server: tuple[asyncio.AbstractEventLoop, asyncio.Server] | None = None
        self._environment_conn: IPCCommunicationPair | None = None

        self._message_forward_map: dict[type, list[Callable[[Any], Coroutine]]] = defaultdict(list)

        self._last_received_response: Any = None

    async def get_environment_state(self) -> EnvironmentState:
        """Retrieve the current state of the environment under this manager."""
        while (await self._check_for_enqueued_message()) is not None:
            pass

        match self._environment_type:
            case EnvironmentType.SUBPROCESS:
                if self._environment_process_handle is None:
                    return "closed"
                if self._environment_process_handle.poll() is not None:
                    return "closed"

        return "idle"

    async def open_connection(self, queue_name: str) -> str | None:
        """Open a connection with an environment of the required type."""

        # Setup socket server
        async def _accept_environment_connection(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
            """Callback for a `asyncio.Server` instance when creating a new connection."""
            if self._environment_conn_server is None:
                raise RuntimeError

            if self._environment_conn is not None:
                logger.error("Creating a new socket connection while there's already an existing one.")

                raise RuntimeError

            loop = asyncio.get_running_loop()

            self._environment_conn = IPCCommunicationPair(reader, writer, loop=loop)

            loop.stop()

        self._environment_conn_server = await create_server_from_event_loop(
            _accept_environment_connection, allowed_hosts=["localhost"], port=0
        )

        port_number = self._environment_conn_server[1].sockets[0].getsockname()[1]
        logger.debug(
            "Creating environment connection server on host '%s' and port '%d'.",
            "localhost",
            port_number,
        )

        # Per EnvironmentType logic
        match self._environment_type:
            case EnvironmentType.SUBPROCESS:
                await self._open_connection_subprocess(queue_name, port_number=port_number)

        # Finish setup of connections between environment and manager
        try:
            running_loop = asyncio.get_running_loop()
            connection_loop = self._environment_conn_server[0]

            async with asyncio.timeout(5.0):
                await running_loop.run_in_executor(None, lambda: connection_loop.run_forever())
        except TimeoutError:
            connection_loop.close()
            self._environment_conn = None

            return "Failed to open environment: Timed out waiting for environment startup (Connection)."
        else:
            if self._environment_conn is None:
                connection_loop.close()
                return "Failed to open environment: No connection has been established."

            self._environment_conn.start_background_reader()

        atexit.register(self.destroy_connection)

    async def close_connection(self) -> str | None:
        """Close the connection with an existing environment."""
        if self._environment_conn is None:
            return "Could not close the environment, since it is already closed."

        await self.ask_environment(CloseEnvironment, CloseEnvironmentResult)

        await self._environment_conn.close()

        self._environment_conn = None
        self._environment_conn_server = None

        match self._environment_type:
            case EnvironmentType.SUBPROCESS:
                if self._environment_process_handle is None:
                    return "Could not close the environment, since it is already closed."

                if (return_code := self._environment_process_handle.poll()) is not None:
                    if return_code != 0:
                        logger.warning(
                            "The environment process has quit with exit code %d.",
                            return_code,
                        )

                self._environment_process_handle = None

        atexit.unregister(self.destroy_connection)

    def destroy_connection(self) -> str | None:
        """Destroy the connection with an existing environment."""
        if self._environment_conn is None:
            return "Could not destroy the environment, since it is already closed."

        if self._environment_conn_server is not None and self._environment_conn_server[0].is_running():
            loop = asyncio.get_event_loop()
            _task = loop.create_task(self._environment_conn.close())
            _task.add_done_callback(lambda _: self._environment_conn_server[0].stop())  # ty: ignore

        self._environment_conn = None

        match self._environment_type:
            case EnvironmentType.SUBPROCESS:
                if self._environment_process_handle is None:
                    return "Could not destroy the environment, since it is already closed."
                self._environment_process_handle.terminate()
                self._environment_process_handle = None

    def add_observer(self, message_type: type, callback: Callable[[Any], Coroutine]):
        """Add a callback for when receiving some message type."""
        self._message_forward_map[message_type].append(callback)

    def remove_observer(self, message_type: type, callback: Callable[[Any], Coroutine]):
        """Remove a callback for when receiving some message type."""
        self._message_forward_map[message_type].remove(callback)

    async def send_message(self, message: tuple):
        """Send a message to the environment."""
        if self._environment_conn is None:
            raise RuntimeError("No communication pair available to send message to the environment.")

        match self._environment_type:
            case EnvironmentType.SUBPROCESS:
                await self._environment_conn.send_message(message)

    @asynccontextmanager
    async def wait_for_environment_response(
        self, rsp_class: type, rsp_parameters: dict[str, Any], timeout: float | None = 5.0
    ):
        """
        Wait for the environment to send some message back.

        Parameters
        ----------
        rsp_class : type
            The type of message to wait for.
        uuid : UUID, optional
            A unique identifier of the message to wait for.
        timeout : float, optional
            Maximum time to wait for the expected message to be received. Defaults to 5.0 seconds.
            A value of 'None' means no maximum time to wait.
        """
        _response = None
        _event = asyncio.Event()

        async def _callback(message):
            nonlocal _response

            if all(
                getattr(message, parameter_name) == parameter_value
                for parameter_name, parameter_value in rsp_parameters.items()
            ):
                _response = message
                _event.set()

        self.add_observer(rsp_class, _callback)

        try:
            yield

            _initial_time = ttime.time()
            while not _event.is_set():
                await self._check_for_enqueued_message(timeout=1.0)

                if timeout is not None and ttime.time() - _initial_time >= timeout:
                    break
        finally:
            self.remove_observer(rsp_class, _callback)

        self._last_received_response = _response

    async def ask_environment(self, req_class: type, rsp_class: type, *args, **kwargs) -> Any:
        """
        Ask the environment for something, and wait for it to respond.

        Parameters
        ----------
        req_class : type
            Type of the request to be made to the environment
        rsp_class : type
            Type of the response expected from the environment
        *args : Sequence[typing.Any]
            Arguments to construct the request object with.
        **kwargs : dict[str, typing.Any]
            Keyword arguments to construct the request object with.

        Returns
        -------
        None
            If the environment did not answer within 5.0 seconds.
        rsp_class object
            The response sent by the environment.

        """
        if self._environment_conn is None:
            logger.error("No connection to the environment has been established.")
            return

        message_uuid = create_uuid()
        async with self.wait_for_environment_response(rsp_class, {"uuid": message_uuid}):
            message = req_class(message_uuid, *args, **kwargs)
            logger.debug("Sending message to environment: %s", str(message))
            await self._environment_conn.send_message(message)

        return self._last_received_response

    async def _check_for_enqueued_message(self, *, timeout: float = 0.0) -> Any:
        """
        Retrieve a new message from the environment, if available.

        Returns
        -------
        None
            If no new message has arrived.
        namedtuple
            If a new message has arrived, the message itself is returned.

        """
        if self._environment_conn is None:
            return

        enqueued_message = await self._environment_conn.read_message(timeout=timeout)
        if enqueued_message is None:
            return

        logger.debug("Received new message from environment: %s", enqueued_message)

        for callback in self._message_forward_map[type(enqueued_message)]:
            await callback(enqueued_message)

        return enqueued_message

    async def _open_connection_subprocess(self, queue_name: str, *, port_number: int) -> None:
        out_pipe = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        err_pipe = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        _out, _err = create_standard_stream_rerouters(f"satellite.{queue_name}.environment.print", out_pipe, err_pipe)

        self._environment_process_handle = subprocess.Popen(
            [
                "satellite-server-environment",
                queue_name,
                str(port_number),
            ],
            stdout=_out,
            stderr=_err,
        )
