from typing import Any, Dict, Generic, List, Optional, Sequence, Type, Union, cast

import automation_entities.context as entities_context
from automation_entities.context import Config, Context, ContextListener, Subcontext
from typing_extensions import override

from .emitters import Emitter, LogLevel, T

# Emitter levels, plus the level values Context.subcontext and Context.log accept.
_Level = Union[entities_context.LogLevel, LogLevel, str]


class _EmitterListener(ContextListener):
    """Deliver one context event to one :class:`Emitter`.

    The context prints nothing of its own. This listener is the trail.
    """

    _emitter: Emitter[Any]
    supports_binary: bool

    def __init__(self, emitter: Emitter[Any]) -> None:
        self._emitter = emitter
        # ``is True`` so a mock emitter, which invents attributes, stays text.
        self.supports_binary = getattr(emitter, "supports_binary", False) is True

    @override
    def log_message(self, level: entities_context.LogLevel, message: str) -> None:
        self._emitter.log_message(LogLevel(level.value), message)

    @override
    def enter_span(self, level: entities_context.LogLevel, message: str) -> None:
        _ = (level, message)
        self._emitter.subcontext()

    @override
    def exit_span(self, depth: int) -> None:
        self._emitter.pop_subcontext(depth)

    @override
    def open_file(self, description: str, extension: str, mode: str) -> Any:
        return self._emitter.log_file(description, extension, mode)


def _as_context_level(
    level: Optional[_Level],
) -> Optional[Union[entities_context.LogLevel, str]]:
    """Map a traverse or entities level onto the value :class:`Context` accepts."""
    if level is None:
        return None
    if isinstance(level, entities_context.LogLevel):
        return level
    if isinstance(level, LogLevel):
        return level.value
    return level


class TraverseContext(Context, Generic[T]):
    """
    :class:`automation_entities.context.Context` that fans out to emitters.

    Each :meth:`add_emitter` registers the emitter as a
    :class:`automation_entities.context.ContextListener` on this trail.
    :meth:`log`, :meth:`subcontext`, and :meth:`log_file` are the base
    methods, so a :meth:`~automation_entities.context.Context.fork` shares
    the listeners and the span stack. :attr:`log_target` is that shared
    context.

    The base writer does not print. Emitters print the trail, which keeps
    a terminal emitter from recording each line twice.

    Binary :meth:`log_file` modes are offered only to emitters with
    :attr:`~automation_traverse.emitters.emitter.Emitter.supports_binary`
    set true. :class:`~automation_traverse.emitters.memory.MemoryEmitter`
    keeps those bytes, including a page screenshot.
    """

    _emitters: List[Emitter[T]]

    def __init__(
        self,
        config_defaults: Optional[  # pyright: ignore[reportUnknownParameterType]
            dict  # pyright: ignore[reportMissingTypeArgument]
        ] = None,
        subcontext_class: Optional[Type[Subcontext]] = None,
    ):
        super().__init__(  # pyright: ignore[reportUnknownMemberType]
            config_defaults, subcontext_class
        )
        self._emitters = []

    def _emitter_owner(self) -> "TraverseContext[T]":
        """Context that owns the emitter list for this trail."""
        owner = self.log_target
        if isinstance(owner, TraverseContext):
            return cast("TraverseContext[T]", owner)
        return self

    @property
    def emitters(self) -> List[Emitter[T]]:
        """
        Emitters registered on this trail.

        A fork reads and writes the log target's list, so adding an emitter
        to either object delivers each event once.
        """
        return self._emitter_owner()._emitters

    @emitters.setter
    def emitters(self, value: List[Emitter[T]]) -> None:
        self._emitter_owner()._replace_emitters(list(value))

    def _replace_emitters(self, emitters: List[Emitter[T]]) -> None:
        kept: List[ContextListener] = []
        for listener in self._listeners:
            if isinstance(listener, _EmitterListener):
                continue
            kept.append(listener)
        self._listeners[:] = kept
        self._emitters = []
        for emitter in emitters:
            self.add_emitter(emitter)

    def add_emitter(self, emitter: Emitter[T]) -> None:
        """
        Add the given *emitter* to the :attr:`emitters` list.

        An emitter already in the list is left where it is, so sharing this
        context logs each event once. The emitter is a listener on the
        log target.
        """
        owner = self._emitter_owner()
        if emitter in owner._emitters:
            return

        owner._emitters.append(emitter)
        owner.add_listener(_EmitterListener(emitter))

    @override
    def _write_line(self, message: str) -> None:
        """
        Leave the indented line to the emitters.

        The base writer would print it as well, and a terminal emitter
        would then record the line twice.
        """
        _ = message

    @override
    def log(
        self,
        message: str,
        level: Optional[_Level] = None,
    ) -> None:
        """
        Log the given *message*.

        *level* defaults to info and is forwarded to the emitters.
        A fork logs on its log target.
        """
        super().log(message, _as_context_level(level))

    @override
    def subcontext(
        self,
        message: str,
        log_level: Optional[_Level] = None,
        *,
        level: Optional[_Level] = None,
    ) -> Subcontext:
        """
        Open a subcontext and fan the header out to the emitters.

        *log_level* and *level* are forwarded to the emitters. *level* wins
        when both are set. The default is info. A fork opens the block on
        the log target, so the depth stays one stack.
        """
        return super().subcontext(
            message,
            None if log_level is None else _as_context_level(log_level),
            level=None if level is None else _as_context_level(level),
        )

    def pop_subcontext(self, context_level: int) -> None:
        """
        Pop all emitters back to the given *context_level*.
        """
        for emitter in self.emitters:
            emitter.pop_subcontext(context_level)

    def log_message(self, log_level: LogLevel, message: str) -> None:
        """
        Log the given *message* at the given *log_level* to all configured
        emitters. For more information on *log_level*, see
        :meth:`emitters.Emitter.log_message`.
        """
        self.log(message, level=log_level)

    def log_debug(self, message: str) -> None:
        """
        log the given *message* at debug level.
        """
        self.log_message(LogLevel.DEBUG, message)

    def log_procedure(self, message: str) -> None:
        """
        log the given *message* at procedure level.
        """
        self.log_message(LogLevel.PROCEDURE, message)

    def log_info(self, message: str) -> None:
        """
        log the given *message* at info level.
        """
        self.log_message(LogLevel.INFO, message)

    def log_skip(self, message: str) -> None:
        """
        log the given *message* at skip level.
        """
        self.log_message(LogLevel.SKIP, message)

    def log_success(self, message: str) -> None:
        """
        log the given *message* at success level.
        """
        self.log_message(LogLevel.SUCCESS, message)

    def log_error(self, message: str) -> None:
        """
        log the given *message* at error level.
        """
        self.log_message(LogLevel.ERROR, message)

    def log_fail(self, message: str) -> None:
        """
        log the given *message* at fail level.
        """
        self.log_message(LogLevel.FAIL, message)

    def log_catastrophic(self, message: str) -> None:
        """
        log the given *message* at catastrophic level.
        """
        self.log_message(LogLevel.CATASTROPHIC, message)

    def log_response(self, task: T, response: Dict[str, Any]) -> None:
        """
        log the given *response* for the given *task*
        """
        for emitter in self.emitters:
            emitter.log_response(task, response)


class SharedLogContext(TraverseContext[T]):
    """
    Context that logs through another context and keeps its own config.

    Prefer :meth:`TraverseContext.fork` for a child task.
    :meth:`automation_traverse.task.Task.use_context` forks, and the fork's
    :attr:`~automation_entities.context.Context.log_target` is the parent.
    This class remains for a caller that already holds the config object.

    .. autoattribute:: shared_context

    :attr:`emitters` is the log target's list, and subcontexts open on that
    target, so log nesting stays on one trail.
    :attr:`automation_entities.context.Context.config` is the object passed
    in. :meth:`set_config_file` reads and does not write; call
    :meth:`automation_entities.context.Config.persist` to write.
    """

    #: context the caller named. The log target may be that context's target.
    shared_context: "TraverseContext[T]"

    config: Config
    _span_owner: Context

    def __init__(self, shared_context: "TraverseContext[T]", config: Config) -> None:
        super().__init__()  # pyright: ignore[reportUnknownMemberType]
        self.shared_context = shared_context
        self._span_owner = shared_context.log_target
        self.config = config


class TraverseSubcontext(Subcontext, Generic[T]):
    """
    :class:`automation_entities.context.Subcontext` that supports multiple
    :class:`automation_traverse.emitters.Emitter` s.

    :meth:`TraverseContext.subcontext` returns the base subcontext. The
    listener hooks move emitter depth. This class remains for a caller
    that builds a subcontext directly.
    """

    tranverse_context: "TraverseContext[T]"

    def __init__(self, context: "Context", tranverse_context: "TraverseContext[T]"):
        super().__init__(context)

        self.tranverse_context = tranverse_context

    @override
    def __enter__(self) -> "TraverseSubcontext[T]":
        _ = super().__enter__()

        for emitter in self.tranverse_context.emitters:
            emitter.subcontext()

        return self

    @override
    def __exit__(self, *args: Any, **kwds: Any) -> None:
        super().__exit__(*args, **kwds)  # pyright: ignore[reportUnknownMemberType]

        self.tranverse_context.pop_subcontext(self.tranverse_context.log_position)


class TraverseFile:
    """
    File-like object that multiplexes multiple file-like objects into one
    object.

    :meth:`TraverseContext.log_file` returns the listener file from
    :meth:`automation_entities.context.Context.log_file`. This class remains
    for a caller that already has the file objects.

    .. autoattribute:: fobjs
    """

    #: file objects wrapped by this class
    fobjs: List[Any]

    def __init__(self, fobjs: Sequence[Any]) -> None:
        self.fobjs = list(fobjs)

    def __enter__(self) -> "TraverseFile":
        return self

    def __exit__(self, *args: Any, **kwds: Any) -> None:
        self.close()

    def write(self, data: Union[str, bytes]) -> int:
        """
        Write *data* to all :attr:`fobjs`.

        Text and bytes are both forwarded. Each file accepts the type that
        matches the mode passed to :meth:`TraverseContext.log_file`.
        """
        if not self.fobjs:
            return len(data)

        counts: List[int] = []
        for fobj in self.fobjs:
            count: int = fobj.write(data)
            counts.append(count)

        return min(counts)

    def close(self) -> None:
        """
        Close all :attr:`fobjs`
        """
        for fobj in self.fobjs:
            fobj.close()
