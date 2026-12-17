import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai.intent import parse_intent, _decode_intent
from backend import init_db, execute_intent, list_events


class LabValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"DATABASE_PATH": str(Path(self.temp.name) / "nested" / "events.db")})
        self.env.start()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.env.stop)
        init_db()

    def test_bad_event_does_not_save(self):
        for fields in ({"title": " "}, {"title": "Test", "kind": "bad"},
                       {"title": "Test", "due_date": "2026-02-30"},
                       {"title": "Test", "date_time": "tomorrow"}):
            result = execute_intent({"action": "create_task", **fields})
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_code"], "validation_error")
        self.assertEqual(list_events(), [])

    def test_no_date_task_is_saved(self):
        self.assertTrue(execute_intent({"action": "create_task", "title": "Read"})["ok"])
        self.assertIsNone(list_events()[0]["due_date"])

    def test_invalid_period(self):
        result = execute_intent({"action": "list_events", "period_start": "2026-12-19T00:00:00+03:00", "period_end": "2026-12-18T00:00:00+03:00"})
        self.assertEqual(result["error_code"], "validation_error")

    def test_force_llm_bypasses_fast_parser(self):
        with patch.dict(os.environ, {"FAST_INTENT": "1"}):
            with patch("ai.intent._call_llm", return_value='{"action":"create_task","title":"Test","kind":"task"}') as model:
                result = parse_intent("Создай задачу купить хлеб", "2026-12-17T12:00:00+03:00", force_llm=True)
                model.assert_called_once()
                self.assertEqual(result["title"], "Test")

    def test_reject_non_string_model_fields(self):
        with self.assertRaises(ValueError):
            _decode_intent({"action": "create_task", "title": ["Test"]})
