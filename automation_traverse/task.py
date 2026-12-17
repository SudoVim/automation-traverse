"""
module pertaining to individual tasks
"""

import ast
import collections
import datetime
import pdb
import traceback
from typing import (
    Any,
    Callable,
    Deque,
    Dict,
    List,
    Literal,
    Mapping,
    Optional,
    Set,
    Tuple,
    Type,
    Union,
    cast,
)

from automation_entities.context import (
    patch_dict,  # pyright: ignore[reportUnknownVariableType]
)
from automation_entities.context import (
    Config,
)
from typing_extensions import override

from .asserter import DictAsserter
from .context import TraverseContext
from .emitters import Emitter, LogLevel

TaskArgValue = Union[None, str, int, float, bool]
TaskAttributes = Mapping[str, TaskArgValue]
TaskTeardown = Callable[[], None]

RUN_SKIP = LogLevel.SKIP
RUN_SUCCESS = LogLevel.SUCCESS
RUN_FAIL = LogLevel.FAIL
RUN_ERROR = LogLevel.ERROR
RUN_CATASTROPHIC = LogLevel.CATASTROPHIC

TaskStatus = Literal[
    RUN_SKIP,
    RUN_SUCCESS,
    RUN_FAIL,
    RUN_ERROR,
    RUN_CATASTROPHIC,
]


class TraceEntry:
    """
    One mark recorded while a task was running.

    :attr:`events` is the route list when :meth:`Task.checkpoint` was given
    a browser and ``events=True``. Otherwise it is ``None``.
    :attr:`detail` holds the keyword arguments passed to :meth:`Task.record`.

    .. autoattribute:: name
    .. autoattribute:: when
    .. autoattribute:: events
    .. autoattribute:: detail
    """

    #: name passed to :meth:`Task.record` or :meth:`Task.checkpoint`
    name: str

    #: when the entry was recorded
    when: datetime.datetime

    #: route events captured at a checkpoint, or ``None``
    events: Optional[List[Dict[str, Any]]]

    #: keyword arguments passed to :meth:`Task.record`
    detail: Dict[str, Any]

    def __init__(
        self,
        name: str,
        *,
        events: Optional[List[Dict[str, Any]]] = None,
        detail: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.name = name
        self.when = datetime.datetime.now()
        self.events = None if events is None else list(events)
        self.detail = dict(detail or {})


class gather_debug:
    """
    descriptor/decorator used to denote a method that is necessary to run
    before teardown in the event the run fails

    :meth:`Task.execute_run` calls these methods when ``gather_debug`` is
    set. That option does not enter pdb. ``debug=True`` drops into the
    debugger, and when both are set these methods run first.

    :meth:`Task.checkpoint` runs these methods while the run is still on
    a named state, including when the task has not failed. A checkpoint
    does not enter pdb.

    .. autoattribute:: fcn
    """

    #: the function tasked with gathering debug data
    fcn: Callable[..., Any]

    def __init__(self, fcn: Callable[..., Any]) -> None:
        self.fcn = fcn

    def __get__(
        self, obj: Optional["Task"] = None, type_: Optional[Type["Task"]] = None
    ) -> Any:
        if obj is None:
            return self

        return self.fcn.__get__(obj, type_)

    def __call__(self, obj: "Task", *args: Any, **kwds: Any) -> Any:
        return self.fcn.__get__(obj, type(obj))(*args, **kwds)


class TaskSkip(Exception):
    """
    exception to raise to skip a task
    """


class TaskMeta(type):
    """
    metaclass for :class:`Task` that preprocesses them to include
    information from their superclasses
    """

    def __new__(cls, name: str, bases: Tuple[Type["Task"], ...], attrs: Dict[str, Any]):
        debug_fcns: Set[gather_debug] = set()
        parents: List[Type["Task"]] = []
        arguments = {}
        config_defaults = {}
        presented_attrs: Set[str] = set()
        if name != "Task":
            for base in bases:
                parents.append(base)
                patch_dict(arguments, base.ARGUMENTS)
                patch_dict(
                    config_defaults,
                    base.CONFIG_DEFAULTS,  # pyright: ignore[reportArgumentType]
                )
                presented_attrs |= set(base.PRESENTED_ATTRS)
                debug_fcns |= set(base.DEBUG_FCNS)

        patch_dict(arguments, attrs.get("ARGUMENTS", {}))
        patch_dict(config_defaults, attrs.get("CONFIG_DEFAULTS", {}))
        presented_attrs |= set(attrs.get("PRESENTED_ATTRS", []))

        for attr in attrs.values():
            if isinstance(attr, gather_debug):
                debug_fcns.add(attr)

        attrs["DEBUG_FCNS"] = debug_fcns
        attrs["PARENTS"] = parents
        attrs["ARGUMENTS"] = arguments
        attrs["CONFIG_DEFAULTS"] = config_defaults
        attrs["PRESENTED_ATTRS"] = sorted(presented_attrs)
        attrs["SETUP_DEFINED"] = "setup" in attrs
        attrs["RUN_DEFINED"] = "run" in attrs

        for attr in presented_attrs:
            if attr not in attrs:
                attrs[attr] = None

        return type.__new__(cls, name, bases, attrs)


class Task(metaclass=TaskMeta):
    """
    Task is the base class of all tasks cases using the traverse task engine.
    When defining a Task, you can optionally define any of the following:

    .. autoattribute:: DISCOVER
    .. autoattribute:: ON_DEMAND
    .. autoattribute:: ARGUMENTS
    .. autoattribute:: CONFIG_DEFAULTS
    .. autoattribute:: PRESENTED_ATTRS

    For the :attr:`DISCOVER` attribute, this value should be set to ``True``
    if the task should be discovered as runnable. Base classes that merely
    provide setup to use an entity should have this value set to ``False``.
    Set :attr:`ON_DEMAND` to ``True`` and leave :attr:`DISCOVER` false when
    the task is runnable on demand: a caller can select it by name, and a
    default suite walk does not pick it up.

    The :attr:`ARGUMENTS` attribute should be a flat ``dict`` mapping argument
    keys to argument types. Each value should only be a numerical, boolean,
    string, or None type. A parent shared by several children is chosen by
    that parent's class and argument values, in any key order.

    The :attr:`CONFIG_DEFAULTS` attribute defines configuration values that
    are required to run this task with their associated default values. This
    ``dict`` will have the loaded configuration patched on top of it.

    :attr:`responses` is an empty list on each instance. :attr:`trace` is
    too. A subclass that overrides ``__init__`` must call
    ``super().__init__`` so both exist. :meth:`checkpoint` and
    :meth:`record` append to :attr:`trace` while ``run`` is still going.

    The :attr:`PRESENTED_ATTRS` attribute defines attributes created during
    the :meth:`setup` method. When running tasks as a graph, each parent node
    will be run in turn, and its presented attributes will be transferred to
    its child nodes. In this way, we can retain the work done by the parent
    node during its setup. The child logs through that parent's context: a
    :meth:`~automation_entities.context.Context.fork` whose
    :attr:`~automation_entities.context.Context.log_target` is the parent, so
    a presented object stays on the context that created it. The child keeps
    its own config: a copy of the parent's config from when the child starts,
    with this task's :attr:`CONFIG_DEFAULTS` filled in where the parent has
    no value. :meth:`set_config_filepath` changes only that copy and does not
    write the file back. Config read through a presented entity is the
    parent's config, not the child's.

    .. autoattribute:: args
    .. autoattribute:: teardown_stack
    .. autoattribute:: status
    .. autoattribute:: context
    .. autoattribute:: config
    .. autoattribute:: start_time
    .. autoattribute:: time_taken
    .. autoattribute:: error
    .. autoattribute:: error_text
    .. autoattribute:: responses
    .. autoattribute:: trace
    .. autoattribute:: checkpoint_name

    .. automethod:: get_config
    .. automethod:: set_config_filepath
    .. automethod:: assert_dict
    .. automethod:: setup
    .. automethod:: run
    .. automethod:: teardown
    .. automethod:: add_teardown
    .. automethod:: teardown_to_function
    .. automethod:: add_emitter
    .. automethod:: use_context
    .. automethod:: patch_attrs
    .. automethod:: record
    .. automethod:: checkpoint
    .. automethod:: execute_setup
    .. automethod:: execute_run
    .. automethod:: execute_teardown
    .. automethod:: execute
    .. automethod:: log_response
    .. automethod:: clone
    """

    #: whether or not this task should be discoverable and runnable
    DISCOVER: bool = False

    #: runnable when selected by name, and omitted from a default suite walk
    ON_DEMAND: bool = False

    #: arguments that this task takes unique from any of its parents
    ARGUMENTS: Dict[str, Union[int, float, bool, str, None]] = {}

    #: default configuration to be applied to this task unique from any of its parents
    CONFIG_DEFAULTS: Mapping[str, Any] = {}

    #: attributes presented to subclasses (anything created during setup)
    PRESENTED_ATTRS: List[str] = []

    # These values are set by TaskMeta and should not be overwritten by the
    # user.
    SETUP_DEFINED: bool = False
    RUN_DEFINED: bool = False
    PARENTS: List[Type["Task"]] = []
    DEBUG_FCNS: Set[gather_debug] = set()

    #: arguments for task
    args: TaskAttributes

    #: stack representing all teardowns
    teardown_stack: Deque[Callable[[], None]]

    #: status of this task if it has one
    status: Optional[TaskStatus]

    #: context used by this task
    context: TraverseContext["Task"]

    #: configuration used by this task
    config: Optional[Config]

    #: time the task started
    start_time: Optional[datetime.datetime]

    #: the amount of time the task took to run
    time_taken: datetime.timedelta

    #: the error raised (if any)
    error: Optional[Exception]

    #: the text of the raised error (if any)
    error_text: Optional[str]

    #: dicts passed to :meth:`log_response`, oldest first. A subclass that
    #: overrides ``__init__`` must call ``super().__init__`` so this exists.
    responses: List[Dict[str, Any]]

    #: marks recorded by :meth:`record` and :meth:`checkpoint`, oldest first
    trace: List[TraceEntry]

    #: checkpoint name while its :class:`gather_debug` methods run
    checkpoint_name: Optional[str]

    # Instance this one was cloned from. TaskManager follows this after
    # RunnerNode.reset replaces the task that was queued.
    _cloned_from: Optional["Task"]

    def __init__(self, args: Optional[TaskAttributes] = None) -> None:
        """
        A subclass that overrides this method must call ``super().__init__``
        so :attr:`responses` and :attr:`trace` exist.
        """
        self.args = args or {}
        self.teardown_stack = collections.deque()
        self.context = TraverseContext["Task"](
            config_defaults=self.CONFIG_DEFAULTS  # pyright: ignore[reportArgumentType]
        )
        self.start_time = None
        self.time_taken = datetime.timedelta()
        self.error = None
        self.error_text = None
        self.status = None
        self.config = None
        self.responses = []
        self.trace = []
        self.checkpoint_name = None
        self._cloned_from = None

    def get_config(self, key: str, skip_empty: bool = True) -> Optional[Any]:
        """
        get the given configuration *key*, which is a dot-separated list
        of the path to the desired configuration field (eg. val1.val2.val3)
        """
        toks = key.split(".")
        if not self.config:
            return None

        parent: Union[Config, Any] = self.config
        for tok in toks:
            if not isinstance(parent, Mapping) or tok not in parent:
                if skip_empty:
                    raise TaskSkip(f"config value {key} not found")

                return None

            parent = parent[tok]
            if parent is None:
                if skip_empty:
                    raise TaskSkip(f"config value {key} not found")

                return None

        return parent

    def set_config_filepath(self, filepath: str) -> None:
        """
        set config file to the given *filepath*
        """
        self.context.set_config_file(filepath)
        self.config = self.context.config

    def assert_dict(self, val: Dict[Any, Any]) -> DictAsserter:
        """
        wrap the given *val* with a :class:`DictAsserter`
        """
        return DictAsserter(self.context, val)

    def setup(self) -> None:
        """
        set up the task
        """
        pass

    def run(self) -> None:
        """
        execute the task
        """
        pass

    def teardown(self) -> None:
        """
        teardown the task
        """
        while self.teardown_stack:
            self.teardown_stack.pop()()

    def add_teardown(self, fcn: TaskTeardown) -> TaskTeardown:
        """
        add a teardown to run; to add arguments to the callback, use
        :class:`functools.partial`
        """
        self.teardown_stack.append(fcn)
        return fcn

    def teardown_to_function(self, fcn: TaskTeardown) -> None:
        """
        teardown to the given function
        """
        while self.teardown_stack:
            curr_fcn = self.teardown_stack.pop()
            curr_fcn()

            if curr_fcn == fcn:
                return

        raise AssertionError(f"function {fcn} not found")

    def add_emitter(self, emitter: Emitter["Task"]) -> None:
        """
        add a new *emitter* to the context
        """
        self.context.add_emitter(emitter)

    def use_context(self, context: TraverseContext["Task"]) -> None:
        """
        Log this task through *context* and keep a copy of its config.

        Emitters already attached to this task are added to *context*.
        This task then logs through a :meth:`TraverseContext.fork` of
        *context*. The fork's log target is *context* when *context* is
        not itself a fork, and the span stack and emitters stay on that
        target. The fork holds a config copied from *context* at this
        moment. Keys in :attr:`CONFIG_DEFAULTS` that the copy does not
        already have are filled in. Keys the copy already has are left
        as they are, including values loaded from a config file. Nothing
        is written back to *context*. The copy's file path starts unset.

        Presented entities stay on *context*. Config read through one of
        those entities is *context*'s config, not this task's copy.
        :meth:`set_config_filepath` reads into this task's copy and does
        not write the file.
        :meth:`automation_entities.context.Config.persist` writes after
        that path is set.
        """
        if self.context is context:
            return

        # Already forked from this context. A second call must not register
        # the emitters again or rebuild the config copy.
        if self.context.log_target is context and self.context is not context:
            return

        for emitter in list(self.context.emitters):
            context.add_emitter(emitter)

        forked = cast(TraverseContext["Task"], context.fork())
        forked.config.fill_missing(  # pyright: ignore[reportUnknownMemberType]
            dict(self.CONFIG_DEFAULTS)
        )
        self.context = forked

    def patch_attrs(self, new_attrs: TaskAttributes) -> None:
        """
        patch instance's attrs with *new_attrs*

        When a value has a ``context`` attribute and this task is not
        logging through a parent context, that attribute is set to this
        task's :attr:`context`. When this task is a fork, an entity that
        already has a context keeps it. A browser opened in the parent's
        :meth:`setup` stays on the context that opened it, and config read
        through that entity is the parent's config, not the child's.
        """
        context = self.context
        shares_parent = context.log_target is not context
        entity_context = context.log_target if shares_parent else context
        for name, attr in new_attrs.items():
            if hasattr(attr, "context") and (
                not shares_parent or getattr(attr, "context", None) is None
            ):
                attr.__setattr__("context", entity_context)

            self.__setattr__(name, attr)

    def record(
        self,
        name: str,
        *,
        events: Optional[List[Dict[str, Any]]] = None,
        **detail: Any,
    ) -> TraceEntry:
        """
        Append a trace entry taken while the task is running.

        This does not run :class:`gather_debug` methods and does not enter
        pdb. The entry stays on :attr:`trace` after the run, including when
        the run succeeds. *events* is copied. *detail* is the keyword
        arguments, stored on :attr:`TraceEntry.detail`.
        """
        entry = TraceEntry(name, events=events, detail=detail)
        self.trace.append(entry)
        return entry

    def checkpoint(
        self,
        name: str,
        browser: Any = None,
        *,
        events: bool = False,
    ) -> TraceEntry:
        """
        Record *name* and run :class:`gather_debug` methods now.

        The collectors run while the current entities are still on this
        state, including when :attr:`status` is still unset and when the
        run later succeeds. This does not enter pdb. ``debug=True`` on
        :meth:`execute_run` still means the debugger, and only after a
        failure. A checkpoint does not drop into pdb when a collector
        raises; the error is logged and the run continues.

        *browser*, when given, is asked for ``screenshot(name=name)``. The
        PNG bytes go through that browser's context ``log_file`` when the
        browser writes them there. ``WebBrowser.screenshot`` does.
        Pass ``events=True`` to also store ``recorded_events()`` on the
        trace entry. That call requires the page recorder to be installed.

        Collectors can read :attr:`checkpoint_name` and the last
        :attr:`trace` entry. The entry is appended before they run.
        """
        recorded: Optional[List[Dict[str, Any]]] = None
        if browser is not None:
            _ = browser.screenshot(name=name)
            if events:
                recorded = list(browser.recorded_events())

        entry = self.record(name, events=recorded)
        previous = self.checkpoint_name
        self.checkpoint_name = name
        try:
            self._run_gather_debug(debug=False, require_status=False)
        finally:
            self.checkpoint_name = previous

        return entry

    def execute_setup(self, debug: bool = False, gather_debug: bool = True) -> None:
        """
        execute the task's setup only

        ``run`` is not called. Failure handling matches :meth:`execute_run`.
        """
        self._execute_phases(debug=debug, gather_debug=gather_debug, run=False)

    def execute_run(self, debug: bool = False, gather_debug: bool = True) -> None:
        """
        execute the task's setup and run only

        *gather_debug* runs :class:`gather_debug` methods when setup or run
        sets a status, and does not enter the debugger. It defaults to
        true. *debug* drops into pdb on failure. When both are set, the
        gather methods run before ``pdb.post_mortem``, so a blocked
        debugger does not skip collection. :meth:`checkpoint` runs those
        methods earlier, while the run is still on a named state, and does
        not enter pdb.
        """
        self._execute_phases(debug=debug, gather_debug=gather_debug, run=True)

    def _execute_phases(self, debug: bool, gather_debug: bool, run: bool) -> None:
        """
        Run setup, and run when *run* is set.

        Failure handling is shared by :meth:`execute_setup` and
        :meth:`execute_run`.
        """
        self.start_time = datetime.datetime.now()
        try:
            if self.SETUP_DEFINED:
                with self.context.subcontext(
                    f"setup {self}", log_level=LogLevel.PROCEDURE
                ):
                    self.setup()

            if run and self.RUN_DEFINED:
                with self.context.subcontext(
                    f"run {self}", log_level=LogLevel.PROCEDURE
                ):
                    self.run()

        except TaskSkip as err:
            self.status = RUN_SKIP
            self.error = err
            self.error_text = traceback.format_exc()
            self.context.log_skip(self.error_text)
            if gather_debug:
                self._run_gather_debug(debug)

        except AssertionError as err:
            self.status = RUN_FAIL
            self.error = err
            self.error_text = traceback.format_exc()
            self.context.log_fail(self.error_text)
            self._collect_failure_debug(debug, gather_debug)

        except Exception as err:
            self.status = RUN_ERROR
            self.error = err
            self.error_text = traceback.format_exc()
            self.context.log_error(self.error_text)
            self._collect_failure_debug(debug, gather_debug)

        self.time_taken += datetime.datetime.now() - self.start_time

    def _run_gather_debug(self, debug: bool, *, require_status: bool = True) -> None:
        """
        Run :class:`gather_debug` methods. A failure there is logged.

        *require_status* skips the call when :attr:`status` is still unset.
        A checkpoint passes false so the collectors see the current state
        before the run has failed.
        """
        if not self.DEBUG_FCNS:
            return

        if require_status and self.status is None:
            return

        try:
            for fcn in self.DEBUG_FCNS:
                where = f" at {self.checkpoint_name}" if self.checkpoint_name else ""
                with self.context.subcontext(
                    f"gather_debug {self} {fcn.fcn.__qualname__}{where}",
                    log_level=LogLevel.PROCEDURE,
                ):
                    fcn(self)

        except Exception:
            self.context.log_error(traceback.format_exc())
            if debug:
                pdb.post_mortem()

    def _collect_failure_debug(self, debug: bool, gather_debug: bool) -> None:
        """
        Collect :class:`gather_debug` evidence, then enter pdb when
        *debug* is set.

        Gather runs first so a blocked debugger does not skip collection.
        Called while the failure is still being handled.
        """
        if gather_debug:
            self._run_gather_debug(debug)

        if debug:
            pdb.post_mortem()

    def execute_teardown(self, debug: bool = False) -> None:
        """
        execute the tests's teardown only
        """
        start_time = datetime.datetime.now()
        try:
            if self.teardown_stack:
                with self.context.subcontext(
                    f"teardown {self}", log_level=LogLevel.PROCEDURE
                ):
                    self.teardown()

        except Exception as err:
            self.status = RUN_CATASTROPHIC
            self.error = err
            self.error_text = traceback.format_exc()
            self.context.log_catastrophic(self.error_text)

            if debug:
                pdb.post_mortem()

        if self.status is None:
            self.status = RUN_SUCCESS

        self.context.log_procedure(f"finished {self} - {self.status.value}")
        self.time_taken += datetime.datetime.now() - start_time

    def execute(
        self, debug: bool = False, gather_debug: bool = True
    ) -> Optional[TaskStatus]:
        """
        Execute the test. If *debug* is set, drop into the pdb post-mortem
        shell on failure. If *gather_debug* is set, run
        :class:`gather_debug` methods when setup or run sets a status,
        without entering the debugger. When both are set, those methods
        run before ``pdb.post_mortem``.
        """
        self.execute_run(debug=debug, gather_debug=gather_debug)
        self.execute_teardown(debug=debug)
        return self.status

    def log_response(self, response: Dict[str, Any]) -> None:
        """
        Log the response of this task to the given *response*.

        *response* is appended to :attr:`responses` and forwarded to
        the task's context, which delivers it to the emitters.
        """
        self.responses.append(response)
        self.context.log_response(self, response)

    def clone(self):
        """
        clone this instance

        The clone has its own :attr:`responses` list.
        :meth:`~automation_traverse.runner.RunnerNode.reset` records the
        instance it replaced, including when a subclass replaces this
        method and does not.
        """
        return self.__class__(self.args)

    @override
    def __str__(self) -> str:
        arg_str = ",".join(f"{k}={repr(v)}" for k, v in self.args.items())
        return f"{self.__class__.__name__}({arg_str})"

    @override
    def __repr__(self) -> str:
        return self.__str__()


def args_from_str(string: str) -> TaskAttributes:
    """
    Generate a ``dict`` of arguments from the given string.
    """
    args: TaskAttributes = {}
    if string:
        for pair in string.split(","):
            toks = pair.split("=", 1)
            if len(toks) != 2:
                raise ValueError(f"arg value {pair} invalid")

            args[toks[0]] = ast.literal_eval(toks[1])

    return args
