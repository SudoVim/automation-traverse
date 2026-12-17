"""
module for running tasks
"""

import collections
import random
from typing import Any, Callable, Deque, Dict, Iterator, List, Optional, Set

from automation_entities.context import (
    patch_dict,  # pyright: ignore[reportUnknownVariableType]
)
from typing_extensions import override

from automation_traverse.emitters.emitter import Emitter

from .task import RUN_CATASTROPHIC, RUN_SKIP, RUN_SUCCESS, Task, TaskStatus


class RunOptions:
    """
    Options describing a run.

    Each attribute below can be passed as a keyword to the constructor.

    .. autoattribute:: random_order
    .. autoattribute:: config_filepath
    .. autoattribute:: emitters
    .. autoattribute:: debug
    .. autoattribute:: gather_debug
    .. autoattribute:: failfast
    .. autoattribute:: rerun_failures
    .. autoattribute:: between_tasks
    """

    #: whether to execute dependent tasks in a random order
    random_order: bool

    #: path to where the config file is
    config_filepath: Optional[str]

    #: optional ``list`` of :class:`Emitter`\s for logging information
    emitters: Optional[List[Emitter[Task]]]

    #: drop into pdb on failure. This does not collect
    #: :class:`~automation_traverse.task.gather_debug` evidence.
    debug: bool

    #: run :class:`~automation_traverse.task.gather_debug` methods when
    #: setup or run sets a status. Defaults to true and does not enter
    #: pdb. When this and :attr:`debug` are both set, those methods run
    #: before ``pdb.post_mortem``.
    gather_debug: bool

    #: whether to fail the run immediately if one of the tasks fails
    failfast: bool

    #: how many times to rerun tasks that failed
    rerun_failures: Optional[int]

    #: function to call whenever a task completes execution
    between_tasks: Optional[Callable[[], None]]

    def __init__(
        self,
        *,
        random_order: bool = False,
        config_filepath: Optional[str] = None,
        emitters: Optional[List[Emitter[Task]]] = None,
        debug: bool = False,
        gather_debug: bool = True,
        failfast: bool = False,
        rerun_failures: Optional[int] = None,
        between_tasks: Optional[Callable[[], None]] = None,
    ) -> None:
        self.random_order = random_order
        self.config_filepath = config_filepath
        self.emitters = emitters
        self.debug = debug
        self.gather_debug = gather_debug
        self.failfast = failfast
        self.rerun_failures = rerun_failures
        self.between_tasks = between_tasks


class StopRun(Exception):
    """
    exeption for immediately stopping a task run
    """


class FinishRun(Exception):
    """
    exeption for signaling to finish a task run
    """


class TaskRun:
    """
    Status and error text of one task after :meth:`RunnerGraph.run`.

    The values are copies from the moment the run recorded the task.
    Changing the task afterwards leaves this record as it was.
    :attr:`error_text` is the traceback, and it is ``None`` when the task
    did not raise. A skip records a traceback too.

    .. autoattribute:: key
    .. autoattribute:: status
    .. autoattribute:: error_text
    .. autoattribute:: task
    """

    #: :meth:`RunnerNode.generate_key` for :attr:`task`
    key: str

    #: :attr:`automation_traverse.task.Task.status` when the task was recorded
    status: Optional[TaskStatus]

    #: traceback from :attr:`automation_traverse.task.Task.error_text`
    error_text: Optional[str]

    #: instance that was recorded. A later reset may clone a replacement.
    task: Task

    def __init__(
        self,
        key: str,
        status: Optional[TaskStatus],
        error_text: Optional[str],
        task: Task,
    ) -> None:
        self.key = key
        self.status = status
        self.error_text = error_text
        self.task = task

    @override
    def __repr__(self) -> str:
        return (
            f"TaskRun(key={self.key!r}, status={self.status!r}, "
            f"error_text={self.error_text!r})"
        )


class RunResult:
    """
    Outcome of :meth:`RunnerGraph.run`.

    ``bool(result)`` is :attr:`success`, so ``if graph.run()`` still means
    the run succeeded. The result is true when every task finished with
    :data:`~automation_traverse.task.RUN_SUCCESS` or
    :data:`~automation_traverse.task.RUN_SKIP`.

    :attr:`tasks` has one :class:`TaskRun` per task except the base
    :class:`~automation_traverse.task.Task` node. That node is skipped
    while the graph runs. Entries follow graph order. A node removed by
    :meth:`RunnerGraph.clean_graph` during the run stays in the list, in
    the order it was removed. :meth:`get` finds one by the node key.

    .. autoattribute:: success
    .. autoattribute:: tasks

    .. automethod:: get
    """

    #: true when every task finished skipped or successful
    success: bool

    #: recorded tasks, base :class:`Task` excluded
    tasks: List[TaskRun]

    def __init__(self, tasks: List[TaskRun], success: bool) -> None:
        # Copy so a later run cannot clear a result the caller already holds.
        self.tasks = list(tasks)
        self.success = success

    def get(self, key: str, index: int = 0) -> TaskRun:
        """
        Return the task recorded under *key*.

        *key* is :meth:`RunnerNode.generate_key`. *index* selects among
        tasks that share a key, in :attr:`tasks` order. The first match
        is 0.

        Raises :class:`KeyError` when nothing matches.
        """
        found = [item for item in self.tasks if item.key == key]
        if index < 0 or index >= len(found):
            raise KeyError(key)

        return found[index]

    def __bool__(self) -> bool:
        return self.success

    @override
    def __repr__(self) -> str:
        summary = ", ".join(
            f"{item.key}={None if item.status is None else item.status.value}"
            for item in self.tasks
        )
        return f"RunResult(success={self.success}, tasks=[{summary}])"


class LiveTask:
    """
    A task that has finished setup and has not run.

    :meth:`RunnerGraph.through_setup` returns this. Use it as a context
    manager. The block receives :attr:`task`. Exiting calls :meth:`close`,
    which tears that task down and tears down the parents setup brought up.
    ``run`` is not called.

    .. autoattribute:: task

    .. automethod:: close
    """

    #: the task whose setup has finished
    task: Task

    _node: "RunnerNode"
    _opts: RunOptions
    _closed: bool

    def __init__(self, node: "RunnerNode", opts: RunOptions) -> None:
        self.task = node.task
        self._node = node
        self._opts = opts
        self._closed = False

    def close(self) -> None:
        """
        Tear the task down, then tear down the parents setup brought up.

        A second call does nothing.
        """
        if self._closed:
            return

        self._closed = True
        self._node.release_after_setup(self._opts)

    def __enter__(self) -> Task:
        return self.task

    def __exit__(self, *args: Any) -> None:
        self.close()


class RunnerGraph:
    """
    Object for organizing tasks into a graph.

    .. autoattribute:: root
    .. autoattribute:: all_nodes

    .. automethod:: add_task
    .. automethod:: reset
    .. automethod:: run
    .. automethod:: through_setup
    """

    #: the root task
    root: Optional["RunnerNode"]

    #: mapping of all task nodes
    all_nodes: Dict[str, "RunnerNode"]

    _task_runs: List[TaskRun]
    _remembered_nodes: Set[int]
    _collecting: bool

    def __init__(self, tasks: List[Task]) -> None:
        self.root = None
        self.all_nodes = {}
        self._task_runs = []
        self._remembered_nodes = set()
        self._collecting = False

        for task in tasks:
            _ = self.add_task(task)

    def add_task(self, task: Task, allow_duplicate: bool = False) -> "RunnerNode":
        """
        Add given *task* to the *graph*
        """
        key = RunnerNode.generate_key(task)
        if key in self.all_nodes:
            node = self.all_nodes[key]

            return self.all_nodes[key]

        parent_nodes: List["RunnerNode"] = []
        for parent in task.PARENTS:
            parent_args = {k: v for k, v in task.args.items() if k in parent.ARGUMENTS}
            parent_nodes.append(self.add_task(parent(parent_args)))

        node = RunnerNode(task, parent_nodes)
        if not allow_duplicate:
            self.all_nodes[key] = node

        if self.root is None:
            self.root = node

        for parent_node in parent_nodes:
            parent_node.children.append(node)

        return node

    def clean_graph(self) -> List["RunnerNode"]:
        """
        Clean the graph of tasks that have finished running.
        """
        if not self.root:
            return []

        remove_nodes: List[RunnerNode] = []
        remove_set: Set[RunnerNode] = set()
        for node in self.root:
            if node.complete:
                remove_nodes.append(node)
                remove_set.add(node)

        # Record before unlinking. TaskManager prunes finished nodes from
        # inside the run, and the caller may only have this method's result.
        if self._collecting:
            for node in remove_nodes:
                self._remember_task(node)

        for node in reversed(remove_nodes):
            key = RunnerNode.generate_key(node.task)
            if key in self.all_nodes:
                del self.all_nodes[key]

            for parent in node.parents:
                parent.children = collections.deque(
                    [n for n in parent.children if n not in remove_set]
                )

        if self.root in remove_set:
            self.root = None

        return remove_nodes

    def reset(self) -> None:
        """
        Reset the graph so that it can be run again
        """
        if self.root is not None:
            self.root.reset(recursive=True)

    def through_setup(
        self, task: Task, opts: Optional["RunOptions"] = None
    ) -> "LiveTask":
        """
        Run *task* through setup and return it still live.

        Parents run to completion, including their ``run`` methods, and
        their presented attributes are applied. *task* then runs
        ``setup`` only. ``run`` has not been called, and nothing has been
        torn down.

        *task* has to be an instance already in this graph. The returned
        :class:`LiveTask` tears *task* and those parents down when it is
        closed. :attr:`RunOptions.between_tasks` stays a zero-argument
        hook and is not used to pass the task out. It runs as nodes finish
        during :meth:`LiveTask.close`, not while the task is still live.

        ``failfast`` does not abort this call. A parent that fails leaves
        its status on *task*, and close still tears the parents down.
        """
        opts = opts or RunOptions()
        key = RunnerNode.generate_key(task)
        node = self.all_nodes.get(key)
        if node is None or node.task is not task:
            raise ValueError(f"task {task} is not in this graph")

        if node.complete or node.run_complete:
            raise RuntimeError(
                f"task {task} is already set up; reset the graph before setting it up again"
            )

        # A failing parent must not raise FinishRun before the caller can
        # look at the task and close it.
        setup_opts = RunOptions(
            random_order=opts.random_order,
            config_filepath=opts.config_filepath,
            emitters=opts.emitters,
            debug=opts.debug,
            gather_debug=opts.gather_debug,
            failfast=False,
            rerun_failures=None,
            between_tasks=opts.between_tasks,
        )
        _ = node.execute_run(opts=setup_opts, include_run=False)
        return LiveTask(node, opts)

    def run(self, opts: Optional["RunOptions"] = None) -> RunResult:
        """
        Run every node and return a :class:`RunResult`.

        ``bool`` of the result is true when every task finished with
        :data:`~automation_traverse.task.RUN_SUCCESS` or
        :data:`~automation_traverse.task.RUN_SKIP`. That is the bool this
        method used to return. :attr:`RunResult.tasks` carries each task's
        status and error text, including when the caller did not keep the
        :class:`~automation_traverse.task.Task` instances.
        """
        opts = opts or RunOptions()
        self._task_runs = []
        self._remembered_nodes = set()
        self._collecting = True
        success = True
        try:
            if self.root is not None:
                failure_iters: int = opts.rerun_failures or 0
                while True:
                    try:
                        _ = self.root.execute(opts=opts)
                        if self.root:
                            self.root.teardown_all(opts)

                    except FinishRun:
                        if self.root:
                            self.root.teardown_all(opts)

                        success = False
                        break

                    except StopRun:
                        success = False
                        break

                    if not self.root:
                        break

                    for node in self.root:
                        if node.task.status not in [RUN_SKIP, RUN_SUCCESS]:
                            success = False

                    if opts.rerun_failures is not None and failure_iters > 0:
                        rerun_nodes: List["RunnerNode"] = []
                        for node in self.root:
                            if node.task.status not in [RUN_SKIP, RUN_SUCCESS]:
                                rerun_nodes.append(node)

                        if rerun_nodes:
                            success = True
                            for node in rerun_nodes:
                                node.reset(recursive=True)
                                for p in list(node.reversed())[1:]:
                                    p.reset()

                            failure_iters -= 1
                            continue

                    if self.root.complete:
                        break

                self.finalize(opts)

            return self._run_result(success)
        finally:
            self._collecting = False

    def _remember_task(self, node: "RunnerNode") -> None:
        """
        Record *node* once for the result of the current run.

        The base :class:`Task` node is omitted. It does not run.
        """
        if id(node) in self._remembered_nodes:
            return

        self._remembered_nodes.add(id(node))
        task = node.task
        if task.__class__ is Task:
            return

        self._task_runs.append(
            TaskRun(
                key=RunnerNode.generate_key(task),
                status=task.status,
                error_text=task.error_text,
                task=task,
            )
        )

    def _run_result(self, success: bool) -> RunResult:
        if self.root is not None:
            for node in self.root:
                self._remember_task(node)

        # The loop above only sees nodes still linked when it checks.
        # clean_graph can unlink a finished task before that, and the
        # result still lists it. A failure there has to fail the run.
        for item in self._task_runs:
            if item.status not in [RUN_SKIP, RUN_SUCCESS]:
                success = False

        return RunResult(self._task_runs, success)

    def finalize(self, opts: Optional["RunOptions"] = None):
        opts = opts or RunOptions()
        for emitter in opts.emitters or []:
            emitter.finalize()


class RunnerNode:
    """
    A single node in the runner graph

    .. autoattribute:: task
    .. autoattribute:: parents
    .. autoattribute:: children
    .. autoattribute:: run_complete
    .. autoattribute:: run_attrs
    .. autoattribute:: children_complete
    .. autoattribute:: complete

    .. automethod:: generate_key
    .. automethod:: reset
    """

    #: task represented by this ndoe
    task: Task

    #: parent nodes of this node
    parents: List["RunnerNode"]

    #: children of this node
    children: Deque["RunnerNode"]

    #: whether or not this node has been run but not yet torn down
    run_complete: bool

    #: attrs that need to be patched to the :attr:`task`
    run_attrs: Dict[str, Any]

    #: whether or not any remaining child nodes no longer need running
    children_complete: bool

    #: whether this node and all of its children have been run and torn down
    complete: bool

    @staticmethod
    def generate_key(task: Task) -> str:
        """
        Generate a key representing this node.

        Argument names are sorted. Two tasks with the same class and the
        same argument values share a key whatever order those keys were
        given in, so children that name one parent build one parent node.
        """
        arg_str = ",".join(
            f"{key}={repr(value)}" for key, value in sorted(task.args.items())
        )
        return f"{task.__class__.__module__}.{task.__class__.__name__}({arg_str})"

    def __init__(self, task: Task, parents: List["RunnerNode"]) -> None:
        self.task = task
        self.parents = parents
        self.children = collections.deque()

        self.run_complete = False
        self.run_attrs = {}
        self.children_complete = False
        self.complete = False

    def reset(
        self, recursive: bool = False, visited: Optional[Set["RunnerNode"]] = None
    ) -> None:
        """
        Reset this node so it can be run again, then recurse to children.

        The new task is whatever :meth:`Task.clone` returns. When that is
        a different instance, ``_cloned_from`` points at the task this
        node was running.
        """
        visited = visited or set()
        if self in visited:
            return

        visited.add(self)
        prev = self.task
        self.task = prev.clone()
        # clone() is overridable and may not record its source. The link
        # has to be set here or prune cannot find the queued tracker.
        if self.task is not prev:
            self.task._cloned_from = prev  # pyright: ignore[reportPrivateUsage]
        self.run_complete = False
        self.run_attrs = {}
        self.children_complete = False
        self.complete = False

        if recursive:
            for child in self.children:
                child.reset(recursive=True, visited=visited)

    def __iter__(self) -> Iterator["RunnerNode"]:
        """
        iterate over all nodes in this graph
        """
        return self.forwards()

    def forwards(
        self, visited: Optional[Set["RunnerNode"]] = None
    ) -> Iterator["RunnerNode"]:
        """
        Iterate over this node and all children in a forwards direction.
        """
        visited = visited if visited is not None else set()
        if self in visited:
            return

        # Yield our node first and mark it as visited
        yield self
        visited.add(self)

        # Recurse to child nodes and ensure we don't loop around to any node
        # that we've already visited.
        for child in self.children:
            for n in child.forwards(visited=visited):
                yield n

    def reversed(
        self, visited: Optional[Set["RunnerNode"]] = None
    ) -> Iterator["RunnerNode"]:
        """
        Iterate over this node, then all parents in a reverse direction.
        """
        visited = visited if visited is not None else set()
        if self in visited:
            return

        # Yield our node first and mark it as visited
        yield self
        visited.add(self)

        # Recurse to parent nodes and ensure we don't loop around to any node
        # that we've already visited.
        for parent in self.parents:
            for n in parent.reversed(visited=visited):
                yield n

    def teardown_all(self, opts: Optional["RunOptions"] = None) -> None:
        """
        Recursively tear down all nodes that have been run but haven't yet
        been torn down.
        """
        opts = opts or RunOptions()
        if not self.run_complete:
            return

        for child in self.children:
            child.teardown_all(opts)

        self.execute_teardown(opts)

    def find_outstanding_nodes(
        self,
        path: Optional[Set["RunnerNode"]] = None,
        outstanding: Optional[Set["RunnerNode"]] = None,
    ) -> Set["RunnerNode"]:
        """
        Traverse the graph and find outstanding nodes.
        """
        outstanding = set() if outstanding is None else outstanding
        for parent in self.parents:
            if path is not None and parent in path:
                continue

            if parent.run_complete:
                outstanding.add(parent)

            else:
                _ = parent.find_outstanding_nodes(path=path, outstanding=outstanding)

        return outstanding

    def teardown_outstanding(
        self,
        outstanding_nodes: Set["RunnerNode"],
        wrt: "RunnerNode",
        opts: Optional["RunOptions"] = None,
    ) -> Set["RunnerNode"]:
        """
        Teardown all outstanding nodes with respect to the given node. The
        purpose here is to ensure that the runlevel is only what the given
        node expects, nothing more.
        """
        opts = opts or RunOptions()
        all_ancestors = set(wrt.reversed())

        # Set of the "highest" nodes in the graph that can be considered
        # outstanding.
        teardown_nodes: Set["RunnerNode"] = {*outstanding_nodes}
        while teardown_nodes:
            teardown_node = None
            if opts.random_order:
                teardown_node = random.choice(list(teardown_nodes))

            else:
                teardown_node = teardown_nodes.__iter__().__next__()

            teardown_nodes.remove(teardown_node)

            # This node needs to be torn down as we aren't related to it.
            if teardown_node not in all_ancestors:
                teardown_node.execute_teardown(opts)
                teardown_nodes |= set(teardown_node.parents)

        return teardown_nodes

    def execute_run(
        self,
        outstanding_nodes: Optional[Set["RunnerNode"]] = None,
        path: Optional[Set["RunnerNode"]] = None,
        opts: Optional["RunOptions"] = None,
        *,
        include_run: bool = True,
    ) -> Set["RunnerNode"]:
        """
        run this task only

        *include_run* false runs setup and leaves the node up.
        :meth:`release_after_setup` tears it down.
        :meth:`RunnerGraph.through_setup` is the caller.
        """
        opts = opts or RunOptions()

        # Take a hatchet to the outstanding nodes of the previous task. The
        # remaining nodes are all our ancestors.
        if outstanding_nodes:
            _ = self.teardown_outstanding(outstanding_nodes, self, opts=opts)

        for parent in self.parents:
            if not parent.run_complete:
                _ = parent.execute_run(path=path, opts=opts)

                # For some reason, our parent could not run. This means we can't
                # run either.
                if not parent.run_complete:
                    return self.find_outstanding_nodes(path=path)

                # They've already modified us and tore themselves down. Just
                # return. We're going to have to recalculate our outstanding
                # nodes, however, because we're left in a wonky state.
                if parent.task.status is not None:
                    return self.find_outstanding_nodes(path=path)

            patch_dict(self.run_attrs, parent.run_attrs)

        outstanding_nodes = self.find_outstanding_nodes(path=path)

        if not self.check_can_run():
            return outstanding_nodes

        ########################################################################
        # At this point, we're going to run this task.
        ########################################################################

        # There's really nothing to execute with the base class. Save us some
        # spam by skipping it.
        if self.task.__class__ != Task:
            shared_context = self._shared_parent_context()
            if shared_context is not None:
                self.task.use_context(shared_context)

            if opts.config_filepath is not None:
                self.task.set_config_filepath(opts.config_filepath)

            for emitter in opts.emitters or []:
                self.task.add_emitter(emitter)

            for emitter in opts.emitters or []:
                emitter.start_task(self.task)

            self.task.patch_attrs(self.run_attrs)
            if include_run:
                self.task.execute_run(debug=opts.debug, gather_debug=opts.gather_debug)
            else:
                self.task.execute_setup(
                    debug=opts.debug, gather_debug=opts.gather_debug
                )

        if include_run:
            self.update_status(opts)
        else:
            # The node is up, with run not started. Close tears it down.
            # Do not propagate status to children or honor failfast here.
            self.run_complete = True

        patch_dict(
            self.run_attrs,
            {
                attr: self.task.__getattribute__(attr)
                for attr in self.task.PRESENTED_ATTRS
            },
        )
        return outstanding_nodes

    def release_after_setup(self, opts: Optional["RunOptions"] = None) -> None:
        """
        Tear down this node and the ancestors :meth:`execute_run` brought up.

        The node itself is first, then parents, so a child releases what it
        opened before the parent releases the entity it presented.
        """
        opts = opts or RunOptions()
        if self.run_complete:
            self.execute_teardown(opts)

        for ancestor in list(self.reversed())[1:]:
            if ancestor.run_complete:
                ancestor.execute_teardown(opts)

    def _shared_parent_context(self) -> Optional[Any]:
        """
        Context shared by the parents that actually run.

        The base :class:`Task` node is skipped during execution, so its
        context never owns presented entities. Parents that are forks of
        one log target count as one trail, even when the context objects
        differ. The child forks the first of those contexts, so it logs
        on that target and copies that parent's config.
        """
        contexts = [
            parent.task.context
            for parent in self.parents
            if parent.task.__class__ is not Task
        ]
        if not contexts:
            return None

        target = contexts[0].log_target
        for context in contexts[1:]:
            if context.log_target is not target:
                return None

        return contexts[0]

    def save_the_children(
        self,
        path: Optional[Set["RunnerNode"]] = None,
        opts: Optional["RunOptions"] = None,
    ) -> None:
        """
        Run child test cases. I just didn't want to call it
        ``execute_children``
        """
        # We've hinted at ourselves to not run our children.
        if not self.run_complete or self.children_complete:
            return

        opts = opts or RunOptions()
        outstanding_nodes: Optional[Set["RunnerNode"]] = None
        last_leftover_children: Set["RunnerNode"] = set()
        while True:
            available_children = [c for c in self.children if not c.check_complete()]
            if opts.random_order:
                random.shuffle(available_children)

            available_children = collections.deque(available_children)
            leftover_children: Set["RunnerNode"] = set()
            finished_children: Set["RunnerNode"] = set()
            while available_children:
                child = available_children.popleft()
                if not child.check_can_run():
                    leftover_children.add(child)
                    continue

                outstanding_nodes = child.execute(
                    outstanding_nodes=outstanding_nodes,
                    path=path,
                    opts=opts,
                )
                if not child.check_complete():
                    leftover_children.add(child)

                else:
                    finished_children.add(child)

            # We're done!
            if not leftover_children:
                break

            # We aren't able to run any of our currently available children
            # twice in a row (or we could only attempt to run one of them this
            # iteration.) Just give up for now.
            elif (
                leftover_children == last_leftover_children
                or len(leftover_children | finished_children) == 1
            ):
                break

            else:
                last_leftover_children = leftover_children

        if outstanding_nodes:
            _ = self.teardown_outstanding(outstanding_nodes, self, opts=opts)

        if not last_leftover_children:
            self.children_complete = True

    def execute_teardown(self, opts: Optional["RunOptions"] = None) -> None:
        """
        Execute the teardown stage
        """
        opts = opts or RunOptions()
        try:
            # There's really nothing to execute with the base class. Save us
            # some spam by skipping it.
            if self.task.__class__ != Task:
                for emitter in opts.emitters or []:
                    emitter.start_task(self.task)

                # Presented entities stay on the context that created them.
                # A child logs through its parent and does not retarget them.
                self.task.patch_attrs(self.run_attrs)
                self.task.execute_teardown(debug=opts.debug)
                for emitter in opts.emitters or []:
                    emitter.end_task(self.task)

                if self.task.status == RUN_CATASTROPHIC:
                    self.run_complete = False
                    for node in self.reversed():
                        node.finish_node(opts)

                    raise StopRun

            else:
                self.task.status = RUN_SUCCESS

            # We're now officially out of this node's runlevel, so mark it as
            # such.
            self.run_complete = False
            self.finish_node(opts)

        except Exception:
            if self.task.__class__ != Task:
                for emitter in opts.emitters or []:
                    emitter.end_task(self.task)

            raise

    def execute(
        self,
        outstanding_nodes: Optional[Set["RunnerNode"]] = None,
        path: Optional[Set["RunnerNode"]] = None,
        opts: Optional["RunOptions"] = None,
    ) -> Set["RunnerNode"]:
        """
        Execute this node to completion
        """
        path = path or set()

        outstanding_nodes = self.execute_run(
            outstanding_nodes=outstanding_nodes,
            path=path,
            opts=opts,
        )

        # There was a short-circuit, and we shouldn't continue with this node's
        # children.
        if not self.run_complete:
            return outstanding_nodes

        path.add(self)

        opts = opts or RunOptions()
        if opts.between_tasks:
            opts.between_tasks()

        # Keep running node's children until it stops getting more to run.
        child_set = set(self.children)
        while True:
            self.save_the_children(path=path, opts=opts)
            after_child_set = set(self.children)
            if child_set == after_child_set:
                break

            self.children_complete = False
            child_set = after_child_set

        path.remove(self)

        self.execute_teardown(opts)

        return outstanding_nodes

    def check_can_run(self) -> bool:
        """
        Check if this node can be run at this point.
        """
        if self.check_complete():
            return False

        return True

    def check_complete(self) -> bool:
        """
        Check if this node is complete.
        """
        if self.complete:
            return True

        return False

    def update_status(self, opts: Optional["RunOptions"] = None) -> None:
        """
        Update status after completing a testinstance run.
        """
        opts = opts or RunOptions()
        self.run_complete = True
        if (
            opts.failfast
            and self.task.status is not None
            and self.task.status != RUN_SKIP
        ):
            self.execute_teardown(opts)
            raise FinishRun

        if self.task.status is None:
            return

        # For bad statuses, propagate to all of our children as we can't run
        # them anyway.
        self.children_complete = True
        for child in self:
            if child == self:
                continue

            child.children_complete = True
            child.complete = True

            child.task.status = self.task.status
            child.task.error = self.task.error
            child.task.error_text = self.task.error_text

    def finish_node(self, opts: Optional["RunOptions"]) -> None:
        """
        Finish this node after a teardown.
        """
        opts = opts or RunOptions()
        self.children_complete = all(c.check_complete() for c in self.children)
        if not self.children_complete:
            self.reset()
            return

        # If it's visited, mark it complete.
        self.complete = True

        if opts.between_tasks:
            opts.between_tasks()

    @override
    def __str__(self) -> str:
        return f"RunnerNode({self.task})"

    @override
    def __repr__(self) -> str:
        return self.__str__()
