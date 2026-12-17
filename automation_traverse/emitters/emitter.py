import collections
import os
from enum import Enum
from typing import IO, Any, Dict, Generic, TypeVar


class LogLevel(Enum):
    """
    Enum indicating the different valid log levels when logging messages to an
    emitter.

    .. autoattribute:: DEBUG
    .. autoattribute:: PROCEDURE
    .. autoattribute:: INFO
    .. autoattribute:: SKIP
    .. autoattribute:: SUCCESS
    .. autoattribute:: ERROR
    .. autoattribute:: FAIL
    .. autoattribute:: CATASTROPHIC
    """

    #: Messages meant to provide deeper insight that isn't always necessary
    DEBUG = "debug"

    #: Messages pertaining to the traversal procedure
    PROCEDURE = "procedure"

    #: Informational messages about what's happening in the task
    INFO = "info"

    #: Message indicating text related to a task skip
    SKIP = "skip"

    #: Message indicating some level of success
    SUCCESS = "success"

    #: Something unexpected happened which may not be recoverable
    ERROR = "error"

    #: A specific condition in the task has failed and is likely recoverable
    FAIL = "fail"

    #: Something unrecoverrable happened that requires human attention
    CATASTROPHIC = "catastrophic"


T = TypeVar("T")


class Emitter(Generic[T]):
    """
    An emitter is an abstraction that exists to determine how various debug
    information is to be passed on to the user. This is done through the
    various hooks that are required to be implememented.

    .. attribute:: tasks

        Ordered mapping of task instances (type ``T``) started under this
        emitter that have not been dropped. Entries remain after
        :meth:`end_task`. :meth:`drop_task` removes one.
        :class:`~automation_traverse.manager.TaskManager` drops a task when
        it prunes that task's node.

    .. attribute:: context_level

        ``int`` context level starting from 0

    .. automethod:: drop_task
    .. automethod:: subcontext
    .. automethod:: pop_subcontext
    .. automethod:: log_message
    .. automethod:: log_file
    .. automethod:: finalize
    """

    tasks: "collections.OrderedDict[T, None]"

    #: Context level starting from 0
    context_level: int

    #: When true, a binary ``log_file`` mode (``"wb"``, ``"ab"``, ``"xb"``)
    #: is delivered to this emitter. Page screenshots need this. The file
    #: returned from :meth:`log_file` has to accept ``bytes``.
    supports_binary: bool = False

    def __init__(self):
        self.context_level = 0
        self.tasks = collections.OrderedDict()

    def start_task(self, instance: T) -> None:
        """
        Hook that exists to inject some behavior in event of a new test
        *instance* starting.
        """
        self.tasks[instance] = None

    def end_task(self, instance: T) -> None:  # pyright: ignore[reportUnusedParameter]
        """
        Hook that exists to inject some behavior in event of a new test
        *instance* ending.

        This does not remove *instance* from :attr:`tasks`. Teardown can run
        more than once for a node, so the entry stays until :meth:`drop_task`.
        """

    def drop_task(self, instance: T) -> None:
        """
        Remove *instance* from :attr:`tasks`.

        If *instance* is not present, this method does nothing. Subclasses
        that track tasks outside :attr:`tasks` should override this hook.
        :meth:`end_task` does not call this method, because teardown can run
        more than once for the same node.
        """
        _ = self.tasks.pop(instance, None)

    def subcontext(self) -> None:
        """
        Enter into a new subcontext. The idea behind this method is to allow
        emitters to nest output inside of other output in an effort to be able
        to collapse and expand text information.

        If overridden by a subclass, be sure to call this original method
        to retain the default functionality.
        """
        self.context_level += 1

    def pop_subcontext(self, context_level: int) -> None:
        """
        Pop subcontext to the given *context_level*, which starts from 0 before
        the first :meth:`subcontext` call.

        If overridden by a subclass, be sure to call this original method
        to retain the default functionality.
        """
        self.context_level = context_level

    def log_message(
        self,
        log_level: LogLevel,  # pyright: ignore[reportUnusedParameter]
        message: str,  # pyright: ignore[reportUnusedParameter]
        end: str = "\n",  # pyright: ignore[reportUnusedParameter]
    ) -> None:
        """
        Log the given *message* at the given *log_level*. If a multi-line
        message is given, it's expected to be handled appropriately by the
        emitter.
        """

    def log_file(
        self,
        description: str,  # pyright: ignore[reportUnusedParameter]
        extension: str,  # pyright: ignore[reportUnusedParameter]
        mode: str = "w",
    ) -> IO[str]:
        """
        Create a file object with the given *description* and file *extension*.
        This object will be used by the caller. It's up to the caller to close
        it when done. The bytes written here are discarded.
        :class:`~automation_traverse.emitters.memory.MemoryEmitter` keeps them.

        *mode* ``"w"`` (the default) is text. A mode that contains ``b`` is
        binary. Binary modes are offered only when :attr:`supports_binary`
        is true.
        """
        return open(os.devnull, mode)

    def log_response(
        self,
        task: T,  # pyright: ignore[reportUnusedParameter]
        response: Dict[str, Any],  # pyright: ignore[reportUnusedParameter]
    ) -> None:
        """
        Log the given *response* for a task.
        """

    def finalize(self):
        """
        Hook for finalizing the emitter in case there's something that needs to
        be cleaned up.
        """
