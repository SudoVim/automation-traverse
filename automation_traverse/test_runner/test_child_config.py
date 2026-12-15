import json
import tempfile
import unittest
from typing import Any, Dict, List
from unittest.mock import MagicMock

from ..emitters import LogLevel
from ..runner import RunnerGraph, RunOptions
from ..task import Task


class _Entity:
    def __init__(self, context: object) -> None:
        self.context = context
        self.opened_on = context


def _write(path: str, payload: Dict[str, str]) -> None:
    with open(path, "w", encoding="utf-8") as config_file:
        json.dump(payload, config_file)


def _observe(task: Any) -> Dict[str, Any]:
    config = task.context.config
    entity_config = task.browser.context.config
    return {
        "onlyA": config.get("onlyA"),
        "onlyB": config.get("onlyB"),
        "clash": config.get("clash"),
        "shared": config.get("shared"),
        "config_is_entity": config is entity_config,
        "entity_is_opened": task.browser.context is task.browser.opened_on,
        "emitters_shared": task.context.emitters is task.browser.context.emitters,
        "entity_onlyA": entity_config.get("onlyA"),
        "entity_onlyB": entity_config.get("onlyB"),
        "entity_clash": entity_config.get("clash"),
        "entity_fromFile": entity_config.get("fromFile"),
        "entity_filepath": entity_config.filepath,
    }


class TestChildConfigIsolation(unittest.TestCase):
    def test_defaults_stay_put_when_a_runs_before_b(self) -> None:
        self._assert_isolated(["a", "b"])

    def test_defaults_stay_put_when_b_runs_before_a(self) -> None:
        self._assert_isolated(["b", "a"])

    def _assert_isolated(self, order: List[str]) -> None:
        with tempfile.TemporaryDirectory() as directory:
            parent_file = f"{directory}/parent.json"
            child_files = {
                "a": f"{directory}/a.json",
                "b": f"{directory}/b.json",
            }
            _write(parent_file, {"fromFile": "parent"})
            _write(child_files["a"], {"fromFile": "child-a"})
            _write(child_files["b"], {"fromFile": "child-b"})
            seen: Dict[str, Dict[str, Any]] = {}
            parent_teardown: Dict[str, Any] = {}
            emitter = MagicMock()

            class Parent(Task):
                DISCOVER = False
                ARGUMENTS = {"store": ""}
                CONFIG_DEFAULTS = {"shared": "from-parent"}
                PRESENTED_ATTRS = ["browser"]

                def setup(self) -> None:
                    self.set_config_filepath(parent_file)
                    self.browser = _Entity(self.context)

                    def remember() -> None:
                        parent_teardown["filepath"] = self.context.config.filepath
                        parent_teardown["fromFile"] = self.context.config.get(
                            "fromFile"
                        )
                        parent_teardown["keys"] = set(self.context.config)
                        parent_teardown["emitters"] = self.context.emitters

                    self.add_teardown(remember)

            class ChildA(Parent):
                DISCOVER = True
                ARGUMENTS = {"store": "", "item": ""}
                CONFIG_DEFAULTS = {
                    "shared": "from-a",
                    "onlyA": "a",
                    "clash": "from-a",
                }

                def run(self) -> None:
                    self.context.log_info("a")
                    seen["a"] = _observe(self)
                    self.set_config_filepath(child_files["a"])
                    seen["a"]["filepath_after"] = self.context.config.filepath
                    seen["a"]["fromFile_after"] = self.context.config.get("fromFile")
                    seen["a"][
                        "entity_filepath_after"
                    ] = self.browser.context.config.filepath

            class ChildB(Parent):
                DISCOVER = True
                ARGUMENTS = {"store": "", "item": ""}
                CONFIG_DEFAULTS = {
                    "shared": "from-b",
                    "onlyB": "b",
                    "clash": "from-b",
                }

                def run(self) -> None:
                    self.context.log_info("b")
                    seen["b"] = _observe(self)
                    self.set_config_filepath(child_files["b"])
                    seen["b"]["filepath_after"] = self.context.config.filepath
                    seen["b"]["fromFile_after"] = self.context.config.get("fromFile")
                    seen["b"][
                        "entity_filepath_after"
                    ] = self.browser.context.config.filepath

            classes = {"a": ChildA, "b": ChildB}
            tasks = [classes[name]({"store": "main", "item": name}) for name in order]
            self.assertTrue(RunnerGraph(tasks).run(RunOptions(emitters=[emitter])))

            child_a = seen["a"]
            self.assertEqual("a", child_a["onlyA"])
            self.assertIsNone(child_a["onlyB"])
            self.assertEqual("from-a", child_a["clash"])
            self.assertEqual("from-parent", child_a["shared"])
            self.assertFalse(child_a["config_is_entity"])
            self.assertTrue(child_a["entity_is_opened"])
            self.assertTrue(child_a["emitters_shared"])
            self.assertIsNone(child_a["entity_onlyA"])
            self.assertIsNone(child_a["entity_onlyB"])
            self.assertIsNone(child_a["entity_clash"])
            self.assertEqual("parent", child_a["entity_fromFile"])
            self.assertEqual(parent_file, child_a["entity_filepath"])
            self.assertEqual(child_files["a"], child_a["filepath_after"])
            self.assertEqual("child-a", child_a["fromFile_after"])
            self.assertEqual(parent_file, child_a["entity_filepath_after"])

            child_b = seen["b"]
            self.assertEqual("b", child_b["onlyB"])
            self.assertIsNone(child_b["onlyA"])
            self.assertEqual("from-b", child_b["clash"])
            self.assertEqual("from-parent", child_b["shared"])
            self.assertFalse(child_b["config_is_entity"])
            self.assertTrue(child_b["entity_is_opened"])
            self.assertTrue(child_b["emitters_shared"])
            self.assertIsNone(child_b["entity_onlyA"])
            self.assertIsNone(child_b["entity_clash"])
            self.assertEqual(child_files["b"], child_b["filepath_after"])
            self.assertEqual("child-b", child_b["fromFile_after"])
            self.assertEqual(parent_file, child_b["entity_filepath_after"])

            self.assertEqual(parent_file, parent_teardown["filepath"])
            self.assertEqual("parent", parent_teardown["fromFile"])
            self.assertNotIn("onlyA", parent_teardown["keys"])
            self.assertNotIn("onlyB", parent_teardown["keys"])
            self.assertNotIn("clash", parent_teardown["keys"])
            self.assertIn(emitter, parent_teardown["emitters"])
            emitter.log_message.assert_any_call(LogLevel.INFO, "a")
            emitter.log_message.assert_any_call(LogLevel.INFO, "b")

            with open(parent_file, encoding="utf-8") as config_file:
                saved = json.load(config_file)
            self.assertEqual("parent", saved["fromFile"])
            self.assertNotIn("onlyA", saved)
            self.assertNotIn("onlyB", saved)
            self.assertNotIn("clash", saved)

    def test_run_options_filepath_stays_on_the_parent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            parent_file = f"{directory}/parent.json"
            child_file = f"{directory}/child.json"
            _write(parent_file, {"fromFile": "parent"})
            _write(child_file, {"fromFile": "child"})
            parent_teardown: Dict[str, Any] = {}

            class Parent(Task):
                DISCOVER = False
                ARGUMENTS = {"store": ""}
                CONFIG_DEFAULTS = {"shared": "from-parent"}

                def setup(self) -> None:
                    def remember() -> None:
                        parent_teardown["filepath"] = self.context.config.filepath
                        parent_teardown["fromFile"] = self.context.config.get(
                            "fromFile"
                        )
                        parent_teardown["keys"] = set(self.context.config)

                    self.add_teardown(remember)

            class ChildA(Parent):
                DISCOVER = True
                ARGUMENTS = {"store": "", "item": ""}
                CONFIG_DEFAULTS = {"onlyA": "a", "clash": "from-a"}

                def run(self) -> None:
                    self.set_config_filepath(child_file)

            class ChildB(Parent):
                DISCOVER = True
                ARGUMENTS = {"store": "", "item": ""}
                CONFIG_DEFAULTS = {"onlyB": "b", "clash": "from-b"}

                def run(self) -> None:
                    self.set_config_filepath(child_file)

            graph = RunnerGraph(
                [
                    ChildA({"store": "main", "item": "a"}),
                    ChildB({"store": "main", "item": "b"}),
                ]
            )
            self.assertTrue(graph.run(RunOptions(config_filepath=parent_file)))
            self.assertEqual(parent_file, parent_teardown["filepath"])
            self.assertEqual("parent", parent_teardown["fromFile"])
            self.assertNotIn("onlyA", parent_teardown["keys"])
            self.assertNotIn("onlyB", parent_teardown["keys"])
            self.assertNotIn("clash", parent_teardown["keys"])
