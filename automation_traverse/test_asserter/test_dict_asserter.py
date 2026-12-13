import unittest
from unittest.mock import MagicMock, patch

from automation_entities.context import Context

from ..asserter import DictAsserter


class DictAsserterTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.context = Context()
        self.val = {"a": 1, "nested": {"b": 2}}
        self.asserter = DictAsserter(self.context, self.val)


class TestGetValue(DictAsserterTestCase):
    def test_hit(self) -> None:
        self.assertEqual(1, self.asserter.get_value("a"))

    def test_missing(self) -> None:
        with self.assertRaises(AssertionError) as cm:
            self.asserter.get_value("missing")

        self.assertIn("does not contain key missing", str(cm.exception))

    def test_nested_returns_dict_asserter(self) -> None:
        nested = self.asserter.get_value("nested")
        self.assertIsInstance(nested, DictAsserter)
        self.assertEqual({"b": 2}, nested.val)
        self.assertEqual(2, nested.get_value("b"))


class TestGetItem(DictAsserterTestCase):
    def test_hit(self) -> None:
        self.assertEqual(1, self.asserter["a"])

    def test_missing(self) -> None:
        with self.assertRaises(AssertionError):
            _ = self.asserter["missing"]

    def test_nested(self) -> None:
        nested = self.asserter["nested"]
        self.assertIsInstance(nested, DictAsserter)
        self.assertEqual(2, nested["b"])


class TestInit(unittest.TestCase):
    @patch("automation_traverse.asserter.pprint.pformat", return_value="fmt")
    def test_sets_val_and_calls_entity(self, mock_pformat: MagicMock) -> None:
        context = Context()
        val = {"x": 1}
        asserter = DictAsserter(context, val)

        self.assertEqual(val, asserter.val)
        mock_pformat.assert_called_once_with(val)
        self.assertIs(context, asserter.context)
