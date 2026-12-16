from typing import Any, Dict, Generic, List, Optional, Sequence, Type, Union

import automation_entities.context as entities_context
from automation_entities.context import Config, Context, Subcontext
from typing_extensions import override

from .emitters import Emitter, LogLevel, T

# Emitter levels, plus the level values Context.subcontext and Context.log accept.
_Level = Union[entities_context.LogLevel, LogLevel, str]


class TraverseContext(Context, Generic[T]):
    """
    :class:`automation_entities.context.Context` that supports multiple
    :class:`Emitter` s.
    """

    emitters: List[Emitter[T]]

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

        self.emitters = []

    def add_emitter(self, emitter: Emitter[T]) -> None:
        """
        Add the given *emitter* to the :attr:`emitters` list.

        An emitter already in the list is left where it is, so sharing this
        context logs each event once.
        """
        if emitter not in self.emitters:
            self.emitters.append(emitter)

    @override
    def subcontext(
        self,
        message: str,
        log_level: Optional[_Level] = None,
        *,
        level: Optional[_Level] = None,
    ) -> "TraverseSubcontext[T]":
        """
        subcontext implementation that creates a :class:`TraverseSubcontext`
        subcontext rather than the original.

        *log_level* and *level* are forwarded to the emitters. *level* wins
        when both are set. The default is info.
        """
        for emitter in self.emitters:
            emitter.log_message(_emitter_level(level, log_level), message)

        return TraverseSubcontext(self, self)

    def pop_subcontext(self, context_level: int) -> None:
        """
        Pop all emitters back to the given *context_level*.
        """
        for emitter in self.emitters:
            emitter.pop_subcontext(context_level)

    @override
    def log(
        self,
        message: str,
        level: Optional[_Level] = None,
    ) -> None:
        """
        Log the given *message*.

        *level* defaults to info and is forwarded to the emitters.
        """
        if level is None:
            self.log_info(message)
            return

        self.log_message(_emitter_level(level), message)

    @override
    def log_file(  # pyright: ignore[reportIncompatibleMethodOverride]
        self, description: str, extension: str, mode: str = "w"
    ) -> "TraverseFile":
        """
        Log the given *description* and create a file of the given *extension*
        and *mode*.
        """
        return TraverseFile(
            [e.log_file(description, extension, mode) for e in self.emitters],
        )

    def log_message(self, log_level: LogLevel, message: str) -> None:
        """
        Log the given *message* at the given *log_level* to all configured
        emitters. For more information on *log_level*, see
        :meth:`emitters.Emitter.log_message`.
        """
        for emitter in self.emitters:
            emitter.log_message(log_level, message)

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

    .. autoattribute:: shared_context

    :attr:`emitters` is :attr:`shared_context`'s list, and subcontexts open
    on :attr:`shared_context`, so log nesting stays on that context.
    :attr:`automation_entities.context.Context.config` is a separate copy.
    Presented entities stay on :attr:`shared_context`, so config read
    through one of them is that context's config, not this copy.
    """

    #: context that owns emitters, subcontexts, and presented entities
    shared_context: "TraverseContext[T]"

    config: Config

    emitters: List[Emitter[T]]

    def __init__(self, shared_context: "TraverseContext[T]", config: Config) -> None:
        super().__init__()  # pyright: ignore[reportUnknownMemberType]
        self.shared_context = shared_context
        self.config = config
        self.emitters = shared_context.emitters

    @override
    def subcontext(
        self,
        message: str,
        log_level: Optional[_Level] = None,
        *,
        level: Optional[_Level] = None,
    ) -> "TraverseSubcontext[T]":
        """
        Open a subcontext on :attr:`shared_context`.
        """
        return self.shared_context.subcontext(message, log_level, level=level)

    @override
    def pop_subcontext(self, context_level: int) -> None:
        """
        Pop :attr:`shared_context` back to *context_level*.
        """
        self.shared_context.pop_subcontext(context_level)


class TraverseSubcontext(Subcontext, Generic[T]):
    """
    :class:`automation_entities.context.Subcontext` that supports multiple
    :class:`automation_traverse.emitters.Emitter` s.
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


def _emitter_level(
    level: Optional[_Level], fallback: Optional[_Level] = None
) -> LogLevel:
    """Map a context log level onto an emitter level.

    *level* wins over *fallback*. A missing level is info.
    """
    chosen = fallback if level is None else level
    if chosen is None:
        return LogLevel.INFO
    if isinstance(chosen, LogLevel):
        return chosen
    if isinstance(chosen, str):
        return LogLevel(chosen)

    return LogLevel(chosen.value)
