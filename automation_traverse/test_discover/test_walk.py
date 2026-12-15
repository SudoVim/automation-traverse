import os
import tempfile
import textwrap
import unittest
from typing import List, Tuple, Type
from unittest.mock import MagicMock, patch

from ..discover import imported_modules, walk_modules, walk_object, walk_tasks
from ..task import Task


class TestWalkObject(unittest.TestCase):
    def test_yields_attributes_on_instance(self) -> None:
        # walk_object uses obj.__getattribute__; pass a module-like instance,
        # not a class object (classes make unbound __getattribute__ calls fail).
        obj = type("Obj", (), {"a": 1, "b": "two"})()
        pairs = dict(walk_object(obj))
        self.assertEqual(1, pairs["a"])
        self.assertEqual("two", pairs["b"])


class TestWalkModules(unittest.TestCase):
    def setUp(self) -> None:
        imported_modules.clear()

    def test_walks_package_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pkg = os.path.join(tmp, "samplepkg")
            os.makedirs(pkg)
            with open(os.path.join(pkg, "__init__.py"), "w", encoding="utf-8") as f:
                f.write("VALUE = 1\n")
            with open(os.path.join(pkg, "mod.py"), "w", encoding="utf-8") as f:
                f.write("VALUE = 2\n")
            with open(os.path.join(pkg, "skip__.py"), "w", encoding="utf-8") as f:
                f.write("VALUE = 3\n")

            found = {path: mod for path, mod in walk_modules(pkg)}
            self.assertIn("samplepkg", found)
            self.assertIn("samplepkg.mod", found)
            self.assertNotIn("samplepkg.skip__", found)
            self.assertEqual(1, found["samplepkg"].VALUE)
            self.assertEqual(2, found["samplepkg.mod"].VALUE)


class TestWalkTasks(unittest.TestCase):
    def setUp(self) -> None:
        imported_modules.clear()

    def _write_tasks_pkg(self, root: str) -> str:
        pkg = os.path.join(root, "taskpkg")
        os.makedirs(pkg)
        with open(os.path.join(pkg, "__init__.py"), "w", encoding="utf-8") as f:
            f.write("")
        with open(os.path.join(pkg, "tasks.py"), "w", encoding="utf-8") as f:
            f.write(textwrap.dedent("""\
                    from automation_traverse.task import Task

                    class Hidden(Task):
                        DISCOVER = False

                    class Visible(Task):
                        DISCOVER = True

                    class OnDemand(Task):
                        ON_DEMAND = True
                    """))
        return pkg

    def test_default_skips_undiscoverable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pkg = self._write_tasks_pkg(tmp)
            found: List[Tuple[str, str, Type[Task]]] = list(walk_tasks(pkg))
            names = {name for _, name, _ in found}
            self.assertIn("Visible", names)
            self.assertNotIn("Hidden", names)
            self.assertNotIn("OnDemand", names)
            self.assertNotIn("Task", names)

    def test_discover_all_includes_undiscoverable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pkg = self._write_tasks_pkg(tmp)
            found = list(walk_tasks(pkg, discover_all=True))
            names = {name for _, name, _ in found}
            self.assertIn("Visible", names)
            self.assertIn("Hidden", names)
            self.assertIn("OnDemand", names)

    def test_include_on_demand_skips_hidden_bases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pkg = self._write_tasks_pkg(tmp)
            found = list(walk_tasks(pkg, include_on_demand=True))
            names = {name for _, name, _ in found}
            self.assertIn("Visible", names)
            self.assertIn("OnDemand", names)
            self.assertNotIn("Hidden", names)
            self.assertNotIn("Task", names)

    @patch("automation_traverse.discover.walk_modules")
    @patch("automation_traverse.discover.walk_object")
    def test_filters_non_tasks(
        self, mock_walk_object: MagicMock, mock_walk_modules: MagicMock
    ) -> None:
        class NotATask:
            DISCOVER = True

        class Discoverable(Task):
            DISCOVER = True

        mock_walk_modules.return_value = [("mod", object())]
        mock_walk_object.return_value = [
            ("NotATask", NotATask),
            ("Discoverable", Discoverable),
            ("value", 123),
        ]
        found = list(walk_tasks("/unused"))
        self.assertEqual([("mod", "Discoverable", Discoverable)], found)
