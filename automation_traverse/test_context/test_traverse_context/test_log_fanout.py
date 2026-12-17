from typing import Any, List
from unittest.mock import MagicMock, create_autospec

from automation_entities.context import LogLevel as ContextLogLevel

from ...context import TraverseContext
from ...emitters import Emitter, LogLevel
from ...emitters.memory import MemoryEmitter
from .common import ContextTestCase


class TestLogFanout(ContextTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.emitter_a = create_autospec(Emitter, instance=True)
        self.emitter_b = create_autospec(Emitter, instance=True)
        self.context.add_emitter(self.emitter_a)
        self.context.add_emitter(self.emitter_b)

    def test_log_message(self) -> None:
        self.context.log_message(LogLevel.INFO, "hello")
        self.emitter_a.log_message.assert_called_once_with(LogLevel.INFO, "hello")
        self.emitter_b.log_message.assert_called_once_with(LogLevel.INFO, "hello")

    def test_log_aliases(self) -> None:
        cases = [
            ("log", LogLevel.INFO, "via-log"),
            ("log_debug", LogLevel.DEBUG, "d"),
            ("log_procedure", LogLevel.PROCEDURE, "p"),
            ("log_info", LogLevel.INFO, "i"),
            ("log_skip", LogLevel.SKIP, "s"),
            ("log_success", LogLevel.SUCCESS, "ok"),
            ("log_error", LogLevel.ERROR, "e"),
            ("log_fail", LogLevel.FAIL, "f"),
            ("log_catastrophic", LogLevel.CATASTROPHIC, "c"),
        ]
        for method_name, level, message in cases:
            self.emitter_a.reset_mock()
            getattr(self.context, method_name)(message)
            self.emitter_a.log_message.assert_called_once_with(level, message)

    def test_log_forwards_level(self) -> None:
        self.context.log("via-level", level=ContextLogLevel.ERROR)
        self.emitter_a.log_message.assert_called_once_with(LogLevel.ERROR, "via-level")

        self.emitter_a.reset_mock()
        self.context.log("via-name", level="debug")
        self.emitter_a.log_message.assert_called_once_with(LogLevel.DEBUG, "via-name")

    def test_log_response(self) -> None:
        task: Any = object()
        self.context.log_response(task, {"a": 1})
        self.emitter_a.log_response.assert_called_once_with(task, {"a": 1})
        self.emitter_b.log_response.assert_called_once_with(task, {"a": 1})

    def test_log_file(self) -> None:
        fobj_a = MagicMock()
        fobj_b = MagicMock()
        fobj_a.write.return_value = 2
        fobj_b.write.return_value = 2
        self.emitter_a.log_file.return_value = fobj_a
        self.emitter_b.log_file.return_value = fobj_b

        result = self.context.log_file("desc", ".txt", "w")
        self.emitter_a.log_file.assert_called_once_with("desc", ".txt", "w")
        self.emitter_b.log_file.assert_called_once_with("desc", ".txt", "w")
        _ = result.write("hi")
        fobj_a.write.assert_called_once_with("hi")
        fobj_b.write.assert_called_once_with("hi")

    def test_subcontext_logs_message(self) -> None:
        with self.context.subcontext("enter", log_level=LogLevel.PROCEDURE):
            pass

        self.emitter_a.log_message.assert_called_once_with(LogLevel.PROCEDURE, "enter")
        self.emitter_a.subcontext.assert_called_once_with()
        self.emitter_a.pop_subcontext.assert_called_once_with(0)

    def test_binary_log_file_skips_a_text_emitter(self) -> None:
        class TextOnly(Emitter[Any]):
            modes: List[str]

            def __init__(self) -> None:
                super().__init__()
                self.modes = []

            def log_file(  # type: ignore[override]
                self, description: str, extension: str, mode: str = "w"
            ) -> Any:
                self.modes.append(mode)
                return super().log_file(description, extension, mode)

        text = TextOnly()
        memory: MemoryEmitter[Any] = MemoryEmitter()
        context_emitters = TraverseContext()
        context_emitters.add_emitter(text)
        context_emitters.add_emitter(memory)

        with context_emitters.log_file("shot", "png", "wb") as handle:
            _ = handle.write(b"\x89PNG")

        self.assertEqual([], text.modes)
        self.assertEqual(b"\x89PNG", memory.get("shot", "png"))
