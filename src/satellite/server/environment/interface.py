from collections import namedtuple
import enum
from typing import TypedDict
from uuid import UUID

HealthCheckStatus = namedtuple("HealthCheckStatus", ("status",))

CloseEnvironment = namedtuple("CloseEnvironment", ("uuid",))
CloseEnvironmentResult = namedtuple("CloseEnvironmentResult", ("uuid",))

RetrieveAllPlanAnnotations = namedtuple("RetrieveAllPlanAnnotations", ("uuid",))
RetrieveAllPlanAnnotationsResult = namedtuple("RetrieveAllPlanAnnotationsResult", ("uuid", "value"))

RetrieveAllDeviceAnnotations = namedtuple("RetrieveAllDeviceAnnotations", ("uuid",))
RetrieveAllDeviceAnnotationsResult = namedtuple("RetrieveAllDeviceAnnotationsResult", ("uuid", "value"))

RunProvidedItem = namedtuple("RunProvidedItem", ("uuid", "item"))
RunProvidedItemResponse = namedtuple("RunProvidedItemResponse", ("uuid", "execute_method"))

ProvidedItemFinished = namedtuple("ProvidedItemFinished", ("uuid", "item", "stop_queue"), defaults=(None, None, False))

PauseExecution = namedtuple("PauseExecution", ("uuid", "is_deferred"))
PauseExecutionResult = namedtuple("PauseExecutionResult", ("uuid", "succeeded", "fail_message"))
RunEnginePaused = namedtuple("RunEnginePaused", ())

ResumeExecution = namedtuple("ResumeExecution", ("uuid",))
ResumeExecutionResult = namedtuple("ResumeExecutionResult", ("uuid", "succeeded", "fail_message"))
RunEngineResumed = namedtuple("RunEngineResumed", ())

StopExecution = namedtuple("StopExecution", ("uuid",))
StopExecutionResult = namedtuple("StopExecutionResult", ("uuid", "succeeded", "fail_message"))

AbortExecution = namedtuple("AbortExecution", ("uuid",))
AbortExecutionResult = namedtuple("AbortExecutionResult", ("uuid", "succeeded", "fail_message"))

HaltExecution = namedtuple("HaltExecution", ("uuid",))
HaltExecutionResult = namedtuple("HaltExecutionResult", ("uuid", "succeeded", "fail_message"))

ListExecutingRuns = namedtuple("ListExecutingRuns", ("uuid", "include_open", "include_closed"))
ListExecutingRunsResult = namedtuple("ListExecutingRunsResult", ("uuid", "run_list", "run_list_uid"))


class HealthStatus(enum.IntEnum):
    """Current status of the environment."""

    Opening = enum.auto()
    Closing = enum.auto()
    Idle = enum.auto()
    Running = enum.auto()


class RunInformation(TypedDict):
    """Information about an individual bluesky run."""

    has_finished: bool
    """Whether this run has already finished all execution."""

    streams: list[str]
    """Names of streams that have been opened by this run."""


class ExecutionInformation(TypedDict):
    """Information about some item execution."""

    uid: UUID
    """Unique identifier for the current execution state."""

    runs: dict[str, RunInformation]
    """Relationship between run UUIDs and their stream information."""
