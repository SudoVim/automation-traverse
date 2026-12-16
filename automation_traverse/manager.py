import asyncio
import builtins
import copy
import logging
import queue as _queue
import threading
import uuid
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from typing_extensions import override

from automation_traverse.runner import RunnerGraph, RunOptions, RunResult
from automation_traverse.task import Task

logger = logging.getLogger(__name__)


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


def _raise_on_done_errors(errors: List[BaseException]) -> None:
    """
    Raise *errors* after every callback in a prune has run.

    One exception is re-raised on its own. Several become an
    ``ExceptionGroup`` when that type exists, which it does on Python
    3.11 and newer. Otherwise the first is re-raised and the rest are
    logged.
    """
    if not errors:
        return

    if len(errors) == 1:
        raise errors[0]

    # 3.11+ can raise these together. 3.10 has no ExceptionGroup, so the
    # first is raised and the rest are only logged.
    group: Any = getattr(builtins, "ExceptionGroup", None)
    if group is not None:
        raise group("on_done callbacks failed", errors)

    for extra in errors[1:]:
        logger.error("on_done callback failed", exc_info=extra)

    raise errors[0]


# Returns the ``(task, meta)`` pairs ready to queue right now.
# Must not block: it runs on the event loop while start_runner is idle
# and on the worker thread from between_tasks.
TaskSource = Callable[[], Iterable[Tuple[Task, Any]]]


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

    Pass ``source`` as any callable that returns ``(task, meta)`` pairs.
    It must not block. Each call returns only the pairs that are ready
    now, and each pair is queued with :meth:`queue_task`. An exception
    from the source is logged and that poll is treated as empty. Pairs
    already queued before the exception stay queued.
    ``idle_poll`` is how many seconds :meth:`start_runner` waits between
    those calls while the graph is empty. It must be greater than zero.

    .. autoattribute:: on_done
    .. autoattribute:: source
    .. autoattribute:: idle_poll
    .. autoattribute:: trackers
    .. autoattribute:: queue

    .. automethod:: queue_task
    .. automethod:: find_task
    .. automethod:: between_tasks
    .. automethod:: find_available_tasks
    .. automethod:: prune_tasks
    .. automethod:: run
    .. automethod:: run_until_idle
    .. automethod:: start_runner
    """

    #: called with each tracker :meth:`prune_tasks` marks done. During a
    #: runner that thread is the worker, not the event loop.
    on_done: Optional[Callable[["TaskTracker"], None]]

    #: non-blocking producer of ``(task, meta)`` pairs ready to queue now
    source: Optional[TaskSource]

    #: seconds :meth:`start_runner` waits between :attr:`source` calls
    #: while the graph is empty. Must be greater than zero.
    idle_poll: float

    #: only queued or running submissions, keyed by tracker UUID
    trackers: Dict[uuid.UUID, "TaskTracker"]

    #: tasks waiting to be admitted to the graph
    queue: "_queue.Queue[Task]"

    _queued_ids: Set[int]
    _trackers_by_task: Dict[int, "TaskTracker"]
    _lock: threading.Lock
    _loop: Optional[asyncio.AbstractEventLoop]
    _work: asyncio.Event
    _inflight: Optional[asyncio.Task[RunResult]]
    _run_opts: Optional[RunOptions]

    def __init__(
        self,
        *,
        on_done: Optional[Callable[["TaskTracker"], None]] = None,
        source: Optional[TaskSource] = None,
        idle_poll: float = 1.0,
    ) -> None:
        # Zero would busy-loop start_runner's idle wait and starve the loop.
        if idle_poll <= 0:
            raise ValueError("idle_poll must be greater than 0")

        super().__init__([])

        self.on_done = on_done
        self.source = source
        self.idle_poll = idle_poll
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
    def run(self, opts: Optional[RunOptions] = None) -> RunResult:
        """
        Run the graph and remember *opts* for :meth:`prune_tasks`.

        The return value is the :class:`RunResult` from
        :meth:`RunnerGraph.run`. ``bool`` of that result is still true
        when the run succeeded.
        """
        return super().run(self._remember_run_options(opts))

    def queue_task(self, task: Task, meta: Any = None) -> "TaskTracker":
        """
        Queue *task* to be run and return the tracker for it.

        *meta* is stored on the tracker and is still there when
        :attr:`on_done` runs. The manager does not interpret it.

        The task is admitted on the next :meth:`find_task` or
        :meth:`between_tasks`. Call this before :meth:`start_runner`, or from
        a task that is already running, to add work to the current run.
        Safe to call from the event loop while the graph runs on a worker.
        :attr:`source` queues each pair it returns through this method.
        """
        task_uuid = uuid.uuid4()
        tracker = TaskTracker(task_uuid, task, meta)
        with self._lock:
            if self._loop is None:
                self._loop = _running_loop()
            tracker._bind_loop(self._loop)  # pyright: ignore[reportPrivateUsage]
            self.trackers[task_uuid] = tracker
            self._trackers_by_task[id(task)] = tracker

        self.queue.put_nowait(task)
        return tracker

    def _queue_from_source(self) -> None:
        """
        Queue every pair :attr:`source` returns right now.

        The callable must not block. Nothing is queued when no source
        was set, or when the source returns an empty iterable. An
        exception from the source is logged and ends this poll. Pairs
        already queued before that exception stay on :attr:`queue`.
        The runner calls the source again on the next poll.
        """
        source = self.source
        if source is None:
            return

        try:
            ready = iter(source())
        except Exception:
            # Logged, not raised, so the runner can poll again.
            logger.exception("task source failed")
            return

        while True:
            try:
                task, meta = next(ready)
            except StopIteration:
                return
            except Exception:
                # End this poll only. Pairs already passed to queue_task stay.
                logger.exception("task source failed")
                return

            _ = self.queue_task(task, meta)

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
        lands between the empty read and the wait is not lost. With a
        :attr:`source`, the wait is at most :attr:`idle_poll` seconds, and
        the source is called again after each timeout. :meth:`queue_task`
        still wakes the wait early. The source must not block.
        """
        while True:
            try:
                return self.queue.get_nowait()
            except _queue.Empty:
                self._work.clear()

            try:
                return self.queue.get_nowait()
            except _queue.Empty:
                pass

            if self.source is None:
                _ = await self._work.wait()
                continue

            try:
                # start_runner waits here. The timeout is what polls the
                # source. queue_task still wakes this early. run_until_idle
                # never reaches this wait; it returns when the graph is empty.
                _ = await asyncio.wait_for(self._work.wait(), self.idle_poll)
            except asyncio.TimeoutError:
                self._queue_from_source()

    async def find_task(self) -> None:
        """
        Prune finished work and return once the graph has something to run.

        Tasks already on :attr:`queue` are admitted immediately. Pairs
        waiting on :attr:`source` are queued first, in the same way as
        :meth:`between_tasks`. When the graph is still empty, wait until a
        task is queued, admit it, then drain any other tasks that arrived
        while waiting. That wait calls :attr:`source` every
        :attr:`idle_poll` seconds.
        """
        self._bind_runner_loop()
        self.prune_tasks()
        self._queue_from_source()
        self.find_available_tasks()
        if self.root is not None:
            return

        task = await self._wait_for_queued_task()
        self._admit(task)
        self.find_available_tasks()

    def between_tasks(self) -> None:
        """
        Prune finished nodes, queue ready source pairs, then admit the queue.

        :attr:`source` is called before the queue is drained, so pairs it
        returns are admitted in this same step. The callable must not
        block. It is skipped when no source was set.

        :meth:`run_until_idle` and :meth:`start_runner` call this after the
        caller's ``between_tasks`` hook on
        :class:`~automation_traverse.runner.RunOptions`. The caller's hook
        is skipped when it was not set. :meth:`run_until_idle` does not
        call :attr:`source` while the graph is idle; it returns instead.
        """
        self.prune_tasks()
        self._queue_from_source()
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

    def _task_chain(self, task: Task) -> List[Task]:
        """
        *task* and each instance it was cloned from, newest first.

        :meth:`~automation_traverse.runner.RunnerNode.reset` clones a task
        for a rerun. The queued instance is the end of the chain.
        """
        chain: List[Task] = []
        seen: Set[int] = set()
        current: Optional[Task] = task
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            chain.append(current)
            current = current._cloned_from  # pyright: ignore[reportPrivateUsage]

        return chain

    def _detach_submission(
        self, task: Task
    ) -> Tuple[Optional["TaskTracker"], bool, List[Task]]:
        """
        Forget the submission for *task* and point its tracker at *task*.

        *task* is the instance on the node being removed, which is the one
        that finished. Earlier clones stay on the returned chain so callers
        can drop them from emitters too.
        """
        chain = self._task_chain(task)
        with self._lock:
            tracker: Optional[TaskTracker] = None
            was_queued = False
            # Keyed by the queued instance. After reset, that id is on an
            # ancestor in _cloned_from, not on the instance that finished.
            for earlier in chain:
                task_id = id(earlier)
                if tracker is None:
                    tracker = self._trackers_by_task.get(task_id)

                _ = self._trackers_by_task.pop(task_id, None)
                if task_id in self._queued_ids:
                    was_queued = True
                    self._queued_ids.remove(task_id)

            if tracker is not None:
                _ = self.trackers.pop(tracker.task_uuid, None)
                # Callers and on_done should see the instance that finished.
                tracker.task = task

        return tracker, was_queued, chain

    def _forget_tracker(self, tracker: "TaskTracker") -> None:
        """
        Drop *tracker* from the maps if this submission is still recorded.

        A callback that queues the same task object again installs a new
        tracker. That submission is left in place.
        """
        with self._lock:
            removed = self.trackers.pop(tracker.task_uuid, None)
            if removed is None:
                # Already dropped before the callback. A re-queue of this
                # task stored a new tracker; leave that one in the maps.
                return

            if self._trackers_by_task.get(id(tracker.task)) is tracker:
                # Pop only our submission. A different tracker means the
                # callback re-queued this same task object.
                _ = self._trackers_by_task.pop(id(tracker.task), None)

    def _notify_finished(self, finished: List["TaskTracker"]) -> None:
        """
        Call :attr:`on_done` for each tracker already removed from the maps.

        Each call forgets that tracker again in a ``finally``. A callback
        that queues the same task object again keeps that new submission.
        Every callback in this batch runs. Exceptions are collected and
        raised after the batch: one exception is re-raised, and several
        become an :class:`ExceptionGroup` on Python 3.11 and newer. On
        older versions the first is re-raised and the rest are logged.
        """
        if self.on_done is None:
            return

        errors: List[BaseException] = []
        for tracker in finished:
            try:
                self.on_done(tracker)
            except Exception as exc:
                # Record it and continue. A later callback in this prune
                # still has to run; the errors are raised after the loop.
                errors.append(exc)
            finally:
                self._forget_tracker(tracker)

        _raise_on_done_errors(errors)

    def prune_tasks(self) -> None:
        """
        Remove finished nodes from the graph.

        Each removed node's task, including a parent task removed with it,
        is dropped from the emitters on the
        :class:`~automation_traverse.runner.RunOptions` this manager last
        used to run. When :meth:`RunnerNode.reset
        <automation_traverse.runner.RunnerNode.reset>` has replaced the
        task, the earlier instances are dropped too.

        Each removed node that came from :attr:`queue` is marked done on its
        :class:`TaskTracker` and on the queue, once that node is removed.
        That tracker is removed from :attr:`trackers`. The caller still holds
        the object :meth:`queue_task` returned. If the node was reset,
        :attr:`TaskTracker.task` is the instance that finished, and
        :attr:`TaskTracker.response` is that instance's list. ``done`` is
        set on the loop that owns the tracker's waiters, which may be a
        different thread from the one running the graph.
        :attr:`on_done` is then called once with each of those trackers, in
        the order the nodes were removed. The callback runs on this thread.
        During :meth:`run_until_idle` and :meth:`start_runner` that thread
        is the worker running the graph, not the event loop.

        Marking the submissions done, removing them from :attr:`trackers`,
        and dropping their tasks from those emitters finishes before any
        callback runs. Each callback also forgets its tracker in a
        ``finally``. A callback that raises still leaves every submission
        removed by this call marked done, forgotten, and dropped from the
        emitters. The remaining callbacks in that call still run. One
        exception is re-raised after the batch. Several are raised
        together as an :class:`ExceptionGroup` on Python 3.11 and newer.
        On older versions the first is re-raised and the rest are logged.
        A callback that queues the same task again keeps that new
        submission.
        """
        emitters = self._run_opts.emitters if self._run_opts is not None else None
        finished: List["TaskTracker"] = []
        for node in self.clean_graph():
            # Drop the tracker before on_done. A raise then cannot skip
            # cleanup, and every submission in this batch is already gone.
            tracker, was_queued, chain = self._detach_submission(node.task)
            if tracker is not None:
                tracker._set_done()  # pyright: ignore[reportPrivateUsage]
                finished.append(tracker)

            if was_queued:
                self.queue.task_done()

            for earlier in chain:
                for emitter in emitters or []:
                    emitter.drop_task(earlier)

        self._notify_finished(finished)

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

    async def _wait_out_graph(self, graph: asyncio.Task[RunResult]) -> None:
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
        :meth:`prune_tasks` drops finished tasks from its emitters. This
        method does not poll :attr:`source` when the graph is idle. It
        returns. While work is queued, :meth:`between_tasks` still pulls
        from the source. A process that stays up for later submissions
        uses :meth:`start_runner`.

        The graph runs on a worker thread. This coroutine does not block
        the event loop for the duration of a task.
        """
        self._bind_runner_loop()
        opts = self._with_between_tasks(opts)
        while True:
            self.prune_tasks()
            self.find_available_tasks()
            if self.root is None:
                # Idle polling lives in start_runner. This returns instead
                # of waiting on the source.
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
        graph has work, then runs it to completion. While the graph is empty
        that wait calls :attr:`source` every :attr:`idle_poll` seconds. The
        source must not block. A source that raises is logged, and the
        runner polls it again. :meth:`queue_task` still wakes the wait.
        A batch that should run and then return uses :meth:`run_until_idle`,
        which does not poll the source once the graph is idle. While that
        run still has work, :meth:`between_tasks` pulls from the source.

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
    .. autoattribute:: meta
    .. autoattribute:: done
    .. autoattribute:: response
    """

    #: identifier for this submission
    task_uuid: uuid.UUID

    #: task that was queued, or the clone that finished after a reset
    task: Task

    #: caller data passed to :meth:`TaskManager.queue_task`
    meta: Any

    #: set once this task has finished and been pruned from the graph
    done: asyncio.Event

    _loop: Optional[asyncio.AbstractEventLoop]

    def __init__(self, task_uuid: uuid.UUID, task: Task, meta: Any = None) -> None:
        self.task_uuid = task_uuid
        self.task = task
        self.meta = meta
        self.done = asyncio.Event()
        self._loop = None

    @property
    def response(self) -> List[Dict[str, Any]]:
        """
        Dicts the task passed to :meth:`Task.log_response`, in call order.

        This is :attr:`Task.responses` on :attr:`task`. After
        :meth:`RunnerNode.reset <automation_traverse.runner.RunnerNode.reset>`,
        :attr:`task` is the instance that finished, so the list is the
        one that run logged.
        """
        return self.task.responses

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
