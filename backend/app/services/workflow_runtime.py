"""Bounded offload for the synchronous Weave execution pipeline."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import ParamSpec, TypeVar


DEFAULT_MAX_ACTIVE_WORKFLOWS = 4
DEFAULT_MAX_QUEUED_WORKFLOWS = 8
DEFAULT_ADMISSION_TIMEOUT_SECONDS = 0.25
_COMPLETION_POLL_SECONDS = 0.001

_P = ParamSpec("_P")
_T = TypeVar("_T")


class WorkflowOverloadedError(RuntimeError):
    """Raised when bounded workflow admission is not available in time."""


class WorkflowRuntimeUnavailableError(RuntimeError):
    """Raised when the application-owned runtime is draining or stopped."""


@dataclass(frozen=True)
class WorkflowRuntimeSnapshot:
    accepting: bool
    admitted: int
    active: int
    queued: int
    capacity: int


class _AdmissionLease:
    """Release one admission permit on the event-loop thread exactly once."""

    def __init__(self, runtime: WorkflowRuntime) -> None:
        self._runtime = runtime
        self._released = False
        self._lock = threading.Lock()

    def release_once(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
        self._runtime._release_admission()


class WorkflowRuntime:
    """Own a bounded executor for complete synchronous task executions."""

    def __init__(
        self,
        *,
        max_active_workflows: int = DEFAULT_MAX_ACTIVE_WORKFLOWS,
        max_queued_workflows: int = DEFAULT_MAX_QUEUED_WORKFLOWS,
        admission_timeout_seconds: float = DEFAULT_ADMISSION_TIMEOUT_SECONDS,
    ) -> None:
        if max_active_workflows < 1:
            raise ValueError("max_active_workflows must be at least 1")
        if max_queued_workflows < 0:
            raise ValueError("max_queued_workflows cannot be negative")
        if admission_timeout_seconds <= 0:
            raise ValueError("admission_timeout_seconds must be positive")

        self.max_active_workflows = max_active_workflows
        self.max_queued_workflows = max_queued_workflows
        self.max_admitted_workflows = (
            max_active_workflows + max_queued_workflows
        )
        self.admission_timeout_seconds = admission_timeout_seconds
        self._executor = ThreadPoolExecutor(
            max_workers=max_active_workflows,
            thread_name_prefix="weave-workflow",
        )
        self._admission = asyncio.Semaphore(self.max_admitted_workflows)
        self._idle = asyncio.Event()
        self._idle.set()
        self._state_lock = threading.Lock()
        self._accepting = True
        self._shutdown_started = False
        self._admitted = 0
        self._active = 0
        self._futures: set[Future[object]] = set()
        self._observers: set[asyncio.Task[None]] = set()

    def snapshot(self) -> WorkflowRuntimeSnapshot:
        with self._state_lock:
            admitted = self._admitted
            active = self._active
            return WorkflowRuntimeSnapshot(
                accepting=self._accepting,
                admitted=admitted,
                active=active,
                queued=max(0, admitted - active),
                capacity=self.max_admitted_workflows,
            )

    async def run(
        self, function: Callable[_P, _T], /, *args: _P.args, **kwargs: _P.kwargs
    ) -> _T:
        """Admit and execute one callable without blocking the event loop."""

        if not self._is_accepting():
            raise WorkflowRuntimeUnavailableError(
                "Workflow runtime is not accepting new work"
            )
        try:
            await asyncio.wait_for(
                self._admission.acquire(),
                timeout=self.admission_timeout_seconds,
            )
        except TimeoutError as exc:
            raise WorkflowOverloadedError(
                "Workflow admission capacity is exhausted"
            ) from exc

        if not self._reserve_admission():
            self._admission.release()
            raise WorkflowRuntimeUnavailableError(
                "Workflow runtime is not accepting new work"
            )

        loop = asyncio.get_running_loop()
        lease = _AdmissionLease(self)
        try:
            worker_future: Future[_T] = self._executor.submit(
                self._invoke, function, args, kwargs
            )
        except Exception:
            lease.release_once()
            raise

        with self._state_lock:
            self._futures.add(worker_future)

        result_future: asyncio.Future[_T] = loop.create_future()

        observer = asyncio.create_task(
            self._observe_worker(worker_future, result_future, lease)
        )
        self._observers.add(observer)
        observer.add_done_callback(self._observers.discard)
        try:
            return await result_future
        except asyncio.CancelledError:
            # This succeeds only while queued. If already running, its admission
            # lease stays owned until the concurrent future really completes.
            worker_future.cancel()
            raise

    async def _observe_worker(
        self,
        worker_future: Future[_T],
        result_future: asyncio.Future[_T],
        lease: _AdmissionLease,
    ) -> None:
        """Observe one worker outcome without releasing cancelled work early."""

        try:
            while not worker_future.done():
                await asyncio.sleep(_COMPLETION_POLL_SECONDS)
            with self._state_lock:
                self._futures.discard(worker_future)
            if worker_future.cancelled():
                if not result_future.done():
                    result_future.cancel()
                return
            error = worker_future.exception()
            if result_future.done():
                return
            if error is not None:
                result_future.set_exception(error)
            else:
                result_future.set_result(worker_future.result())
        finally:
            lease.release_once()

    async def wait_for_idle(self, timeout: float | None = None) -> None:
        """Wait for all admitted work to release its capacity."""

        if timeout is None:
            await self._idle.wait()
        else:
            await asyncio.wait_for(self._idle.wait(), timeout=timeout)

    async def shutdown(self) -> None:
        """Stop admission, cancel queued work, and wait for running work."""

        with self._state_lock:
            if self._shutdown_started:
                already_started = True
            else:
                self._shutdown_started = True
                self._accepting = False
                futures = list(self._futures)
                already_started = False
        if already_started:
            await self.wait_for_idle()
            return

        for future in futures:
            future.cancel()

        # Shutdown is deliberately draining: queued futures are cancelled and
        # running synchronous work is allowed to finish because Python threads
        # cannot be terminated safely. Provider timeouts remain the hard bound.
        self._executor.shutdown(wait=True, cancel_futures=True)
        observers = list(self._observers)
        if observers:
            await asyncio.gather(*observers, return_exceptions=True)
        await self.wait_for_idle()

    def _invoke(
        self,
        function: Callable[_P, _T],
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> _T:
        with self._state_lock:
            self._active += 1
        try:
            return function(*args, **kwargs)  # type: ignore[arg-type]
        finally:
            with self._state_lock:
                self._active -= 1

    def _is_accepting(self) -> bool:
        with self._state_lock:
            return self._accepting

    def _reserve_admission(self) -> bool:
        with self._state_lock:
            if not self._accepting:
                return False
            self._admitted += 1
            self._idle.clear()
            return True

    def _release_admission(self) -> None:
        with self._state_lock:
            if self._admitted < 1:
                raise RuntimeError("Workflow admission released more than once")
            self._admitted -= 1
            idle = self._admitted == 0
        self._admission.release()
        if idle:
            self._idle.set()
