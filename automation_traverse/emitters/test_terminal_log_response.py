import unittest
from typing import Any
from unittest.mock import MagicMock, patch

from .emitter import LogLevel
from .terminal import TerminalEmitter


class TestLogResponse(unittest.TestCase):
    def test_logs_procedure_response(self) -> None:
        fobj = MagicMock()
        emitter = TerminalEmitter(use_color=False, fobj=fobj, flush=False)
        task: Any = object()

        with patch.object(emitter, "log_message") as mock_log:
            emitter.log_response(task, {"status": "ok"})
            mock_log.assert_called_once()
            args = mock_log.call_args[0]
            self.assertEqual(LogLevel.PROCEDURE, args[0])
            self.assertIn("Response for task:", args[1])
            self.assertIn("status", args[1])
            self.assertIn("ok", args[1])
