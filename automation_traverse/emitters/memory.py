"""
emitter that keeps the bytes written through log_file
"""

from typing import Any, List, Optional, Union

from typing_extensions import override

from .emitter import Emitter, T


class FileRecord:
    """
    One file retained by :class:`MemoryEmitter`.

    :attr:`data` is the bytes written so far. It grows as the caller
    writes and stays after the caller closes the file. :attr:`task` is
    the task that was active when the file was opened, or ``None`` when
    no task was active.

    .. autoattribute:: task
    .. autoattribute:: description
    .. autoattribute:: extension
    .. autoattribute:: mode
    .. autoattribute:: data
    """

    #: task active at :meth:`MemoryEmitter.log_file`, if any
    task: Optional[Any]

    #: description passed to :meth:`MemoryEmitter.log_file`
    description: str

    #: extension passed to :meth:`MemoryEmitter.log_file`
    extension: str

    #: mode passed to :meth:`MemoryEmitter.log_file`
    mode: str

    #: bytes written, updated on each write and kept after close
    data: bytes

    def __init__(
        self,
        task: Optional[Any],
        description: str,
        extension: str,
        mode: str,
    ) -> None:
        self.task = task
        self.description = description
        self.extension = extension
        self.mode = mode
        self.data = b""


class _RetainedFile:
    """
    File object whose writes are copied onto a :class:`FileRecord`.
    """

    _record: FileRecord
    _binary: bool
    _chunks: List[bytes]
    closed: bool

    def __init__(self, record: FileRecord, binary: bool) -> None:
        self._record = record
        self._binary = binary
        self._chunks = []
        self.closed = False

    def write(self, data: Union[str, bytes, bytearray]) -> int:
        if self.closed:
            raise ValueError("I/O operation on closed file")

        if self._binary:
            if not isinstance(data, (bytes, bytearray)):
                raise TypeError(
                    f"a bytes-like object is required, not {type(data).__name__!r}"
                )

            raw = bytes(data)
            count = len(raw)
        else:
            if not isinstance(data, str):
                raise TypeError(
                    f"write() argument must be str, not {type(data).__name__}"
                )

            raw = data.encode("utf-8")
            count = len(data)

        self._chunks.append(raw)
        self._record.data = b"".join(self._chunks)
        return count

    def flush(self) -> None:
        """
        The record already holds every write.
        """

    def close(self) -> None:
        self.closed = True
        self._record.data = b"".join(self._chunks)

    def __enter__(self) -> "_RetainedFile":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()


class MemoryEmitter(Emitter[T]):
    """
    :class:`Emitter` that keeps the bytes passed to :meth:`log_file`.

    :attr:`supports_binary` is true, so a page screenshot written with
    mode ``"wb"`` is kept here. A text emitter is not asked for that mode.

    Each call appends one :class:`FileRecord`. The key is the active
    task, the description, the extension, and the position among matches.
    :meth:`get` reads one record back. Pass the task to limit the match.
    Omit it to match any task. ``index`` ``0`` is the first match.

    Text modes store UTF-8 bytes. A mode that contains ``b`` stores the
    bytes as written. Each call is its own record, including append mode.

    Records stay after :meth:`finalize` and :meth:`drop_task`.
    :meth:`RunnerGraph.run <automation_traverse.runner.RunnerGraph.run>`
    finalizes emitters before it returns, and a manager may drop the task
    after that. The bytes are still here.

    The task on a record is the one :meth:`start_task` opened most recently
    and :meth:`end_task` has not closed. Teardown calls :meth:`start_task`
    again for that same task; the record stays on it.

    .. autoattribute:: records

    .. automethod:: get
    .. automethod:: log_file
    """

    #: page screenshots and other binary artifacts are stored
    supports_binary: bool = True

    #: files opened through :meth:`log_file`, in call order
    records: List[FileRecord]

    _active: List[T]

    def __init__(self) -> None:
        super().__init__()
        self.records = []
        self._active = []

    @override
    def start_task(self, instance: T) -> None:
        super().start_task(instance)
        # Teardown starts the task that is already active. Pushing it again
        # would leave it active after the matching end_task.
        if self._active and self._active[-1] is instance:
            return

        self._active.append(instance)

    @override
    def end_task(self, instance: T) -> None:
        super().end_task(instance)
        if self._active and self._active[-1] is instance:
            _ = self._active.pop()

    def get(
        self,
        description: str,
        extension: str,
        *,
        task: Optional[T] = None,
        index: int = 0,
    ) -> bytes:
        """
        Return the bytes stored for *description* and *extension*.

        *task* limits the match to files opened while that task was
        active. Omit it to match every task. *index* selects among the
        matches in the order the files were opened.

        Raises :class:`KeyError` when nothing matches.
        """
        matches: List[FileRecord] = []
        for record in self.records:
            if record.description != description or record.extension != extension:
                continue

            if task is not None and record.task is not task:
                continue

            matches.append(record)

        if index < 0 or index >= len(matches):
            raise KeyError((description, extension, index))

        return matches[index].data

    @override
    def log_file(
        self,
        description: str,
        extension: str,
        mode: str = "w",
    ) -> Any:
        """
        Open a file that copies its writes into :attr:`records`.

        The caller closes the file. Writes are readable through
        :meth:`get` before that close, and the record remains after it.
        """
        task = self._active[-1] if self._active else None
        record = FileRecord(task, description, extension, mode)
        self.records.append(record)
        return _RetainedFile(record, binary="b" in mode)
