import json
import tempfile
import unittest
from typing import Any, List
from unittest.mock import MagicMock, create_autospec

from automation_entities.context import Config

from ..asserter import DictAsserter
from ..context import SharedLogContext
from ..emitters import Emitter
from ..task import Task, TaskSkip, args_from_str
from .common import ChildTask, SuccessTask


class AttrObj:
    context: Any = None


class TestGetConfig(unittest.TestCase):
    def test_no_config_returns_none(self) -> None:
        task = SuccessTask()
        self.assertIsNone(task.get_config("a.b"))

    def test_hit(self) -> None:
        task = SuccessTask()
        task.config = Config({"a": {"b": 5}})
        self.assertEqual(5, task.get_config("a.b"))

    def test_missing_skip_empty_raises(self) -> None:
        task = SuccessTask()
        task.config = Config({"a": {}})
        with self.assertRaises(TaskSkip):
            task.get_config("a.b")

    def test_missing_skip_empty_false(self) -> None:
        task = SuccessTask()
        task.config = Config({"a": {}})
        self.assertIsNone(task.get_config("a.b", skip_empty=False))

    def test_none_value_skip_empty(self) -> None:
        task = SuccessTask()
        task.config = Config({"a": None})
        with self.assertRaises(TaskSkip):
            task.get_config("a")

    def test_none_value_skip_empty_false(self) -> None:
        task = SuccessTask()
        task.config = Config({"a": None})
        self.assertIsNone(task.get_config("a", skip_empty=False))


class TestAssertDict(unittest.TestCase):
    def test_wraps_dict(self) -> None:
        task = SuccessTask()
        asserter = task.assert_dict({"k": "v"})
        self.assertIsInstance(asserter, DictAsserter)
        self.assertEqual({"k": "v"}, asserter.val)
        self.assertIs(task.context, asserter.context)


class TestTeardownHelpers(unittest.TestCase):
    def test_add_teardown_and_teardown(self) -> None:
        task = SuccessTask()
        calls: List[str] = []
        task.add_teardown(lambda: calls.append("a"))
        task.add_teardown(lambda: calls.append("b"))
        task.teardown()
        self.assertEqual(["b", "a"], calls)
        self.assertEqual(0, len(task.teardown_stack))

    def test_teardown_to_function(self) -> None:
        task = SuccessTask()
        calls: List[str] = []

        def first() -> None:
            calls.append("first")

        def second() -> None:
            calls.append("second")

        task.add_teardown(first)
        task.add_teardown(second)
        task.teardown_to_function(first)
        self.assertEqual(["second", "first"], calls)
        self.assertEqual(0, len(task.teardown_stack))

    def test_teardown_to_function_missing(self) -> None:
        task = SuccessTask()
        task.add_teardown(lambda: None)
        with self.assertRaises(AssertionError) as cm:
            task.teardown_to_function(lambda: None)
        self.assertIn("not found", str(cm.exception))


class TestUseContext(unittest.TestCase):
    def test_keeps_existing_config_and_adds_missing_keys(self) -> None:
        holder = SuccessTask()
        holder.context.config["overridden"] = "kept"
        holder.context.config["parent_key"] = "kept-parent"
        child = ChildTask()
        emitter = MagicMock()
        child.add_emitter(emitter)

        child.use_context(holder.context)

        self.assertIs(holder.context, child.context.log_target)
        self.assertIsNot(holder.context, child.context)
        self.assertIsNot(holder.context.config, child.context.config)
        self.assertEqual("kept", child.context.config["overridden"])
        self.assertEqual("kept-parent", child.context.config["parent_key"])
        self.assertEqual("child_val", child.context.config["child_key"])
        self.assertNotIn("child_key", holder.context.config)
        self.assertEqual("kept", holder.context.config["overridden"])
        self.assertEqual([emitter], holder.context.emitters)
        self.assertIs(holder.context.emitters, child.context.emitters)

        child.use_context(holder.context)
        self.assertEqual([emitter], holder.context.emitters)
        self.assertEqual("child_val", child.context.config["child_key"])

    def test_fills_a_missing_nested_key_on_the_child_copy(self) -> None:
        holder = SuccessTask()
        holder.context.config["db"] = {"host": "kept"}

        class Nested(Task):
            CONFIG_DEFAULTS = {"db": {"host": "replaced", "port": 5432}}

        nested = Nested()
        nested.use_context(holder.context)
        self.assertEqual("kept", nested.context.config["db"]["host"])
        self.assertEqual(5432, nested.context.config["db"]["port"])
        self.assertEqual({"host": "kept"}, dict(holder.context.config["db"]))
        self.assertIsNot(holder.context.config["db"], nested.context.config["db"])

    def test_siblings_keep_their_own_defaults(self) -> None:
        holder = SuccessTask()

        class OnlyA(Task):
            CONFIG_DEFAULTS = {"onlyA": "a", "clash": "from-a"}

        class OnlyB(Task):
            CONFIG_DEFAULTS = {"onlyB": "b", "clash": "from-b"}

        earlier = OnlyB()
        later = OnlyA()
        earlier.use_context(holder.context)
        later.use_context(holder.context)

        self.assertEqual("b", earlier.context.config["onlyB"])
        self.assertNotIn("onlyA", earlier.context.config)
        self.assertEqual("from-b", earlier.context.config["clash"])
        self.assertEqual("a", later.context.config["onlyA"])
        self.assertNotIn("onlyB", later.context.config)
        self.assertEqual("from-a", later.context.config["clash"])
        self.assertNotIn("onlyA", holder.context.config)
        self.assertNotIn("onlyB", holder.context.config)
        self.assertNotIn("clash", holder.context.config)

    def test_logs_through_the_shared_context(self) -> None:
        holder = SuccessTask()
        emitter = MagicMock()
        holder.add_emitter(emitter)
        child = ChildTask()
        child.use_context(holder.context)

        child.context.log_info("hello")
        emitter.log_message.assert_called()
        with child.context.subcontext("inner"):
            self.assertEqual(1, holder.context.log_position)

        self.assertEqual(0, holder.context.log_position)
        child.context.pop_subcontext(0)
        emitter.pop_subcontext.assert_called_with(0)

    def test_set_config_filepath_stays_on_the_child(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            parent_file = f"{directory}/parent.json"
            child_file = f"{directory}/child.json"
            with open(parent_file, "w", encoding="utf-8") as parent_obj:
                json.dump({"fromFile": "parent"}, parent_obj)
            with open(child_file, "w", encoding="utf-8") as child_obj:
                json.dump({"fromFile": "child"}, child_obj)

            holder = SuccessTask()
            holder.set_config_filepath(parent_file)
            child = ChildTask()
            child.use_context(holder.context)
            child.set_config_filepath(child_file)

            self.assertEqual(parent_file, holder.context.config.filepath)
            self.assertEqual("parent", holder.context.config["fromFile"])
            self.assertNotIn("child_key", holder.context.config)
            self.assertEqual(child_file, child.context.config.filepath)
            self.assertEqual("child", child.context.config["fromFile"])
            self.assertEqual("child_val", child.context.config["child_key"])


class TestSharedLogContext(unittest.TestCase):
    def test_logs_on_the_named_context(self) -> None:
        holder = SuccessTask()
        emitter = MagicMock()
        holder.add_emitter(emitter)
        shared = SharedLogContext(holder.context, holder.context.config)

        shared.log_info("hello")

        emitter.log_message.assert_called()
        self.assertIs(holder.context, shared.log_target)
        self.assertIs(holder.context.emitters, shared.emitters)
        self.assertIs(holder.context.config, shared.config)


class TestPatchAttrs(unittest.TestCase):
    def test_sets_attrs_and_rewrites_context(self) -> None:
        task = SuccessTask()
        obj = AttrObj()
        other_context = MagicMock()
        obj.context = other_context

        task.patch_attrs({"presented": 1, "entity": obj})
        self.assertEqual(1, task.presented)  # type: ignore[attr-defined]
        self.assertIs(obj, task.entity)  # type: ignore[attr-defined]
        self.assertIs(task.context, obj.context)

    def test_shared_child_leaves_an_existing_entity_context(self) -> None:
        holder = SuccessTask()
        child = ChildTask()
        child.use_context(holder.context)
        entity = AttrObj()
        entity.context = holder.context
        unset = AttrObj()
        unset.context = None

        child.patch_attrs({"entity": entity, "unset": unset})

        self.assertIs(holder.context, entity.context)
        self.assertIs(holder.context, unset.context)
        self.assertIsNot(child.context, entity.context)


class TestClone(unittest.TestCase):
    def test_clone_copies_args_and_class(self) -> None:
        task = ChildTask({"shared": 9, "child_only": False})
        task.responses.append({"kept": True})
        clone = task.clone()
        self.assertIsInstance(clone, ChildTask)
        self.assertIsNot(task, clone)
        self.assertEqual(task.args, clone.args)
        self.assertEqual([], clone.responses)
        self.assertIsNot(task.responses, clone.responses)
        self.assertIsNone(clone._cloned_from)
        self.assertEqual([{"kept": True}], task.responses)


class TestAddEmitter(unittest.TestCase):
    def test_adds_to_context(self) -> None:
        task = SuccessTask()
        emitter = create_autospec(Emitter, instance=True)
        task.add_emitter(emitter)
        self.assertIn(emitter, task.context.emitters)


class TestStrRepr(unittest.TestCase):
    def test_str_with_args(self) -> None:
        task = SuccessTask({"a": 1, "b": "x"})
        text = str(task)
        self.assertTrue(text.startswith("SuccessTask("))
        self.assertIn("a=1", text)
        self.assertIn("b='x'", text)
        self.assertEqual(text, repr(task))


class TestArgsFromStr(unittest.TestCase):
    def test_empty(self) -> None:
        self.assertEqual({}, args_from_str(""))

    def test_parses_literals(self) -> None:
        self.assertEqual(
            {"a": 1, "b": "hi", "c": True, "d": None},
            args_from_str("a=1,b='hi',c=True,d=None"),
        )

    def test_invalid_pair(self) -> None:
        with self.assertRaises(ValueError):
            args_from_str("novalue")


class TestLogResponse(unittest.TestCase):
    def test_delegates_to_context(self) -> None:
        task = SuccessTask()
        emitter = MagicMock()
        task.add_emitter(emitter)
        task.log_response({"ok": True})
        task.log_response({"n": 2})
        emitter.log_response.assert_any_call(task, {"ok": True})
        emitter.log_response.assert_any_call(task, {"n": 2})
        self.assertEqual([{"ok": True}, {"n": 2}], task.responses)
        other = SuccessTask()
        self.assertEqual([], other.responses)
