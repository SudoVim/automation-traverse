import asyncio
import copy
import queue as _queue
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, Set

from typing_extensions import override

from automation_traverse.runner import RunnerGraph, RunOptions
from automation_traverse.task import Task


def _running_loop() -> Optional[asyncio.AbstractEventLoop]:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _call_on_loop(
    loop: Optional[asyncio.AbstractEventLoop], callback: Callable[[], None]
) -> None:
    """Run *callback* on *loop* from whichever thread is calling."""
    if loop is None or _running_loop() is loop:
        callback()
        return

    try:
        _ = loop.call_soon_threadsafe(callback)
    except RuntimeError:
        # The loop is already closed. Still run the callback so an
        # asyncio.Event flag updates for is_set() observers.
        callback()


class _TaskQueue(_queue.Queue[Task]):  # pyright: ignore[reportIndexIssue]
    """Thread-safe queue that wakes :meth:`TaskManager.find_task` on put."""

    _notify: Callable[[], None]

    def __init__(self, notify: Callable[[], None]) -> None:
        super().__init__()
        self._notify = notify

    @override
    def put(
        self,
        item: Task,
        block: bool = True,
        timeout: Optional[float] = None,
    ) -> None:
        super().put(item, block, timeout)
        self._notify()


class TaskManager(RunnerGraph):
    """
    :class:`RunnerGraph` that runs tasks as they are queued and can admit
    further tasks between nodes of an in-progress run.

    :meth:`run_until_idle` and :meth:`start_runner` execute the graph on a
    worker thread, so the event loop stays free while a task runs.
    :meth:`queue_task` is safe to call from that loop during a run.

    Pass ``on_done`` as a keyword to be called with each
    :class:`TaskTracker` that :meth:`prune_tasks` marks done. The callback
    runs on the thread that is pruning. During those runner methods that
    thread is the worker, not the event loop.

    .. autoattribute:: on_done
    .. autoattribute:: trackers
    .. autoattribute:: queue

    .. automethod:: queue_task
    .. automethod:: find_task
    .. automethod:: between_tasks
    .. automethod:: find_available_tasks
    .. automethod:: prune_tasks
    .. automethod:: run_until_idle
    .. automethod:: start_runner
    """

    #: called with each tracker :meth:`prune_tasks` marks done. During a
    #: runner that thread is the worker, not the event loop.
    on_done: Optional[Callable[["TaskTracker"], None]]

    #: only queued or running submissions, keyed by tracker UUID
    trackers: Dict[uuid.UUID, "TaskTracker"]

    #: tasks waiting to be admitted to the graph
    queue: "_queue.Queue[Task]"

    _queued_ids: Set[int]
    _trackers_by_task: Dict[int, "TaskTracker"]
    _lock: threading.Lock
    _loop: Optional[asyncio.AbstractEventLoop]
    _work: asyncio.Event
    _inflight: Optional[asyncio.Task[bool]]
    _run_opts: Optional[RunOptions]

    def __init__(
        self, *, on_done: Optional[Callable[["TaskTracker"], None]] = None
    ) -> None:
        super().__init__([])

        self.on_done = on_done
        self.trackers = {}
        self._queued_ids = set()
        self._trackers_by_task = {}
        self._lock = threading.Lock()
        # Loop that owns TaskTracker.done waiters. Rebound to the running
        # loop each time run_until_idle or start_runner starts.
        self._loop = None
        self._work = asyncio.Event()
        self._inflight = None
        # Emitters from the RunOptions this manager last used to run.
        self._run_opts = None
        self.queue = _TaskQueue(self._signal_work)

    def _signal_work(self) -> None:
        _call_on_loop(self._loop, self._work.set)

    def _bind_runner_loop(self) -> None:
        """
        Point the manager and its trackers at the loop that is running now.
        """
        loop = asyncio.get_running_loop()
        with self._lock:
            if self._loop is not None and self._loop is not loop:
                self._work = asyncio.Event()
            self._loop = loop
            for tracker in self.trackers.values():
                tracker._bind_loop(loop)  # pyright: ignore[reportPrivateUsage]

    def _remember_run_options(self, opts: Optional[RunOptions]) -> RunOptions:
        """
        Keep *opts* so :meth:`prune_tasks` can drop tasks from its emitters.
        """
        opts = opts or RunOptions()
        self._run_opts = opts
        return opts

    @override
    def run(self, opts: Optional[RunOptions] = None) -> bool:
        return super().run(self._remember_run_options(opts))

    def queue_task(self, task: Task) -> "TaskTracker":
        """
        Queue *task* to be run and return the tracker for it.

        The task is admitted on the next :meth:`find_task` or
        :meth:`between_tasks`. Call this before :meth:`start_runner`, or from
        a task that is already running, to add work to the current run.
        Safe to call from the event loop while the graph runs on a worker.
        """
        task_uuid = uuid.uuid4()
        tracker = TaskTracker(task_uuid, task)
        with self._lock:
            if self._loop is None:
                self._loop = _running_loop()
            tracker._bind_loop(self._loop)  # pyright: ignore[reportPrivateUsage]
            self.trackers[task_uuid] = tracker
            self._trackers_by_task[id(task)] = tracker

        self.queue.put_nowait(task)
        return tracker

    def _admit(self, task: Task) -> None:
        """
        Take *task*, already removed from :attr:`queue`, and add it to the graph.
        """
        with self._lock:
            self._queued_ids.add(id(task))

        # The same class and arguments can be queued repeatedly. Leaving the
        # node out of ``all_nodes`` keeps each instance linked under the shared
        # parent so it actually runs.
        _ = self.add_task(task, allow_duplicate=True)

    async def _wait_for_queued_task(self) -> Task:
        """
        Return the next queued task, waiting if the queue is empty.

        The queue is checked again after clearing the wake-up, so a put that
        lands between the empty read and the wait is not lost.
        """
        while True:
            try:
                return self.queue.get_nowait()
            except _queue.Empty:
                self._work.clear()

            try:
                return self.queue.get_nowait()
            except _queue.Empty:
                _ = await self._work.wait()

    async def find_task(self) -> None:
        """
        Prune finished work and return once the graph has something to run.

        Tasks already on :attr:`queue` are admitted immediately. When the graph
        is empty, wait until a task is queued, admit it, then drain any other
        tasks that arrived while waiting.
        """
        self._bind_runner_loop()
        self.prune_tasks()
        self.find_available_tasks()
        if self.root is not None:
            return

        task = await self._wait_for_queued_task()
        self._admit(task)
        self.find_available_tasks()

    def between_tasks(self) -> None:
        """
        Prune finished nodes, then admit every task already on :attr:`queue`.

        :meth:`run_until_idle` and :meth:`start_runner` call this after the
        caller's ``between_tasks`` hook on
        :class:`~automation_traverse.runner.RunOptions`. The caller's hook
        is skipped when it was not set.
        """
        self.prune_tasks()
        self.find_available_tasks()

    def find_available_tasks(self) -> None:
        """
        Admit every task currently waiting on :attr:`queue`.
        """
        while True:
            try:
                task = self.queue.get_nowait()

            except _queue.Empty:
                break

            self._admit(task)

    def prune_tasks(self) -> None:
        """
        Remove finished nodes from the graph.

        Each removed node's task, including a parent task removed with it,
        is dropped from the emitters on the
        :class:`~automation_traverse.runner.RunOptions` this manager last
        used to run.

        Each removed node that came from :attr:`queue` is marked done on its
        :class:`TaskTracker` and on the queue, once that node is removed.
        That tracker is removed from :attr:`trackers`. The caller still holds
        the object :meth:`queue_task` returned, including the task and its
        status. ``done`` is set on the loop that owns the tracker's waiters,
        which may be a different thread from the one running the graph.
        :attr:`on_done` is then called once with each of those trackers, in
        the order the nodes were removed. The callback runs on this thread.
        During :meth:`run_until_idle` and :meth:`start_runner` that thread
        is the worker running the graph, not the event loop.

        Marking the submissions done, removing them from :attr:`trackers`,
        and dropping their tasks from those emitters finishes before any
        callback runs, so a callback that raises still leaves every
        submission removed by this call marked done, forgotten, and dropped
        from the emitters. The exception propagates, and callbacks later in
        that same call are not run.
        """
        emitters = self._run_opts.emitters if self._run_opts is not None else None
        finished: List["TaskTracker"] = []
        for node in self.clean_graph():
            task_id = id(node.task)
            with self._lock:
                tracker = self._trackers_by_task.pop(task_id, None)
                was_queued = task_id in self._queued_ids
                if was_queued:
                    self._queued_ids.remove(task_id)
                if tracker is not None:
                    _ = self.trackers.pop(tracker.task_uuid, None)

            if tracker is not None:
                tracker._set_done()  # pyright: ignore[reportPrivateUsage]
                finished.append(tracker)

            if was_queued:
                self.queue.task_done()

            for emitter in emitters or []:
                emitter.drop_task(node.task)

        if self.on_done is None:
            return

        for tracker in finished:
            self.on_done(tracker)

    async def _await_inflight(self) -> None:
        """
        Wait until any graph started earlier has finished.

        A cancel here does not start another graph. The earlier run keeps
        going under the task that started it.
        """
        while True:
            inflight = self._inflight
            if inflight is None or inflight.done():
                return
            try:
                _ = await asyncio.shield(inflight)
            except asyncio.CancelledError:
                raise
            except Exception:
                return

    async def _wait_out_graph(self, graph: asyncio.Task[bool]) -> None:
        """Wait until *graph* finishes, including across further cancels."""
        while not graph.done():
            try:
                _ = await asyncio.shield(graph)
            except asyncio.CancelledError:
                continue

        if graph.cancelled():
            return
        exc = graph.exception()
        if exc is not None:
            raise exc

    async def _run_graph(self, opts: RunOptions) -> None:
        """
        Run the graph on a worker thread.

        A second :meth:`start_runner` or :meth:`run_until_idle` waits until
        this run finishes, so two graphs never mutate the manager at once.
        Cancellation waits until this run returns, so teardown still runs,
        and is then propagated. A further cancel does not abandon the worker.
        If the run raises after a cancel, that error is chained on the
        :exc:`asyncio.CancelledError`.
        """
        await self._await_inflight()
        graph = asyncio.create_task(asyncio.to_thread(self.run, opts))
        self._inflight = graph
        try:
            try:
                _ = await asyncio.shield(graph)
            except asyncio.CancelledError as cancel:
                try:
                    await self._wait_out_graph(graph)
                except Exception as exc:
                    raise cancel from exc
                raise cancel
        finally:
            if self._inflight is graph:
                self._inflight = None

    def _with_between_tasks(self, opts: Optional[RunOptions]) -> RunOptions:
        """
        Copy *opts* and chain its ``between_tasks`` hook with :meth:`between_tasks`.

        The caller's hook runs first, so work it queues is admitted in that
        same step. The caller's object is left unchanged. ``None`` starts
        from a new :class:`~automation_traverse.runner.RunOptions`.

        The copy is remembered for :meth:`prune_tasks`, so finished tasks are
        dropped from its emitters.
        """
        opts = copy.copy(opts) if opts else RunOptions()
        user_hook = opts.between_tasks

        def hook() -> None:
            if user_hook is not None:
                user_hook()
            self.between_tasks()

        opts.between_tasks = hook
        return self._remember_run_options(opts)

    async def run_until_idle(self, opts: Optional[RunOptions] = None) -> None:
        """
        Run every queued task and return when the graph is idle.

        Tasks queued before this call, and tasks queued from a running
        task, are admitted and run. The caller's *opts* are copied and left
        unchanged. On the copy, ``between_tasks`` runs the caller's hook, if
        one was set, and then :meth:`between_tasks`. That copy is kept so
        :meth:`prune_tasks` drops finished tasks from its emitters. A process
        that stays up for later submissions uses :meth:`start_runner`.

        The graph runs on a worker thread. This coroutine does not block
        the event loop for the duration of a task.
        """
        self._bind_runner_loop()
        opts = self._with_between_tasks(opts)
        while True:
            self.prune_tasks()
            self.find_available_tasks()
            if self.root is None:
                return

            await self._run_graph(opts)

    async def start_runner(self, opts: Optional[RunOptions] = None) -> None:
        """
        Run queued tasks until cancelled.

        The caller's *opts* are copied and left unchanged. On the copy,
        ``between_tasks`` runs the caller's hook, if one was set, and then
        :meth:`between_tasks`, so tasks queued while a run is in progress
        are admitted between nodes. That copy is kept so :meth:`prune_tasks`
        drops finished tasks from its emitters. Each iteration waits until the
        graph has work, then runs it to completion. A batch that should run
        and then return uses :meth:`run_until_idle`.

        The graph runs on a worker thread. This coroutine does not block
        the event loop for the duration of a task. Cancelling it finishes
        the current graph run, then raises :exc:`asyncio.CancelledError`.
        Starting another runner while that run is still finishing waits
        for it instead of running a second graph.
        """
        self._bind_runner_loop()
        opts = self._with_between_tasks(opts)
        while True:
            await self.find_task()
            assert self.root is not None

            await self._run_graph(opts)


class TaskTracker:
    """
    Handle for a task submitted through :meth:`TaskManager.queue_task`.

    Awaiting the tracker waits until :attr:`done` is set. ``done`` is an
    :class:`asyncio.Event`, set on the loop associated with this tracker.

    .. autoattribute:: task_uuid
    .. autoattribute:: task
    .. autoattribute:: done
    """

    #: identifier for this submission
    task_uuid: uuid.UUID

    #: task that was queued
    task: Task

    #: set once this task has finished and been pruned from the graph
    done: asyncio.Event

    _loop: Optional[asyncio.AbstractEventLoop]

    def __init__(self, task_uuid: uuid.UUID, task: Task) -> None:
        self.task_uuid = task_uuid
        self.task = task
        self.done = asyncio.Event()
        self._loop = None

    def _bind_loop(self, loop: Optional[asyncio.AbstractEventLoop]) -> None:
        if loop is not None:
            self._loop = loop

    def _set_done(self) -> None:
        """
        Set :attr:`done` on the tracker's loop and return once that has happened.

        ``on_done`` runs after this returns, on the pruning thread, and
        callers observe ``done`` as already set.
        """
        loop = self._loop
        if loop is None or _running_loop() is loop or not loop.is_running():
            self.done.set()
            return

        ready = threading.Event()

        def mark() -> None:
            self.done.set()
            ready.set()

        try:
            _ = loop.call_soon_threadsafe(mark)
        except RuntimeError:
            self.done.set()
            return

        _ = ready.wait()

    def __await__(self) -> Any:
        return self.done.wait().__await__()
