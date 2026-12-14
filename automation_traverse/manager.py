import copy
import uuid
from asyncio import Event, Queue, QueueEmpty
from typing import Any, Dict, Optional, Set

from automation_traverse.runner import RunnerGraph, RunOptions
from automation_traverse.task import Task


class TaskManager(RunnerGraph):
    """
    :class:`RunnerGraph` that runs tasks as they are queued and can admit
    further tasks between nodes of an in-progress run.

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

    #: mapping of tracker UUID to its tracking object
    trackers: Dict[uuid.UUID, "TaskTracker"]

    #: tasks waiting to be admitted to the graph
    queue: Queue[Task]

    _queued_ids: Set[int]
    _trackers_by_task: Dict[int, "TaskTracker"]

    def __init__(self) -> None:
        super().__init__([])

        self.trackers = {}
        self.queue = Queue[Task]()
        # Ids of tasks taken off the queue and not yet marked done.
        self._queued_ids = set()
        self._trackers_by_task = {}

    def queue_task(self, task: Task) -> "TaskTracker":
        """
        Queue *task* to be run and return the tracker for it.

        The task is admitted on the next :meth:`find_task` or
        :meth:`between_tasks`. Call this before :meth:`start_runner`, or from
        a task that is already running, to add work to the current run.
        """
        task_uuid = uuid.uuid4()
        tracker = TaskTracker(task_uuid, task)
        self.trackers[task_uuid] = tracker
        self._trackers_by_task[id(task)] = tracker
        self.queue.put_nowait(task)
        return tracker

    def _admit(self, task: Task) -> None:
        """
        Take *task*, already removed from :attr:`queue`, and add it to the graph.
        """
        self._queued_ids.add(id(task))
        # The same class and arguments can be queued repeatedly. Leaving the
        # node out of ``all_nodes`` keeps each instance linked under the shared
        # parent so it actually runs.
        _ = self.add_task(task, allow_duplicate=True)

    async def find_task(self) -> None:
        """
        Prune finished work and return once the graph has something to run.

        Tasks already on :attr:`queue` are admitted immediately. When the graph
        is empty, wait until a task is queued, admit it, then drain any other
        tasks that arrived while waiting.
        """
        self.prune_tasks()
        self.find_available_tasks()
        if self.root is not None:
            return

        task = await self.queue.get()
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

            except QueueEmpty:
                break

            self._admit(task)

    def prune_tasks(self) -> None:
        """
        Remove finished nodes from the graph.

        Each removed node that came from :attr:`queue` is marked done on its
        :class:`TaskTracker` and on the queue, once that node is removed.
        """
        for node in self.clean_graph():
            task_id = id(node.task)
            tracker = self._trackers_by_task.pop(task_id, None)
            if tracker is not None:
                tracker.done.set()

            if task_id in self._queued_ids:
                self._queued_ids.remove(task_id)
                self.queue.task_done()

    def _with_between_tasks(self, opts: Optional[RunOptions]) -> RunOptions:
        """
        Copy *opts* and chain its ``between_tasks`` hook with :meth:`between_tasks`.

        The caller's hook runs first, so work it queues is admitted in that
        same step. The caller's object is left unchanged. ``None`` starts
        from a new :class:`~automation_traverse.runner.RunOptions`.
        """
        opts = copy.copy(opts) if opts else RunOptions()
        user_hook = opts.between_tasks

        def hook() -> None:
            if user_hook is not None:
                user_hook()
            self.between_tasks()

        opts.between_tasks = hook
        return opts

    async def run_until_idle(self, opts: Optional[RunOptions] = None) -> None:
        """
        Run every queued task and return when the graph is idle.

        Tasks queued before this call, and tasks queued from a running
        task, are admitted and run. The caller's *opts* are copied and left
        unchanged. On the copy, ``between_tasks`` runs the caller's hook, if
        one was set, and then :meth:`between_tasks`. A process that stays up
        for later submissions uses :meth:`start_runner`.
        """
        opts = self._with_between_tasks(opts)
        while True:
            self.prune_tasks()
            self.find_available_tasks()
            if self.root is None:
                return

            _ = self.run(opts)

    async def start_runner(self, opts: Optional[RunOptions] = None) -> None:
        """
        Run queued tasks until cancelled.

        The caller's *opts* are copied and left unchanged. On the copy,
        ``between_tasks`` runs the caller's hook, if one was set, and then
        :meth:`between_tasks`, so tasks queued while a run is in progress
        are admitted between nodes. Each iteration waits until the graph has
        work, then runs it to completion. A batch that should run and then
        return uses :meth:`run_until_idle`.
        """
        opts = self._with_between_tasks(opts)
        while True:
            await self.find_task()
            assert self.root is not None

            _ = self.run(opts)


class TaskTracker:
    """
    Handle for a task submitted through :meth:`TaskManager.queue_task`.

    Awaiting the tracker waits until :attr:`done` is set.

    .. autoattribute:: task_uuid
    .. autoattribute:: task
    .. autoattribute:: done
    """

    #: identifier for this submission
    task_uuid: uuid.UUID

    #: task that was queued
    task: Task

    #: set once this task has finished and been pruned from the graph
    done: Event

    def __init__(self, task_uuid: uuid.UUID, task: Task) -> None:
        self.task_uuid = task_uuid
        self.task = task
        self.done = Event()

    def __await__(self) -> Any:
        return self.done.wait().__await__()
