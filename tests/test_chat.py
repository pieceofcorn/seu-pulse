import json
import tempfile
import unittest
from pathlib import Path
from seu_pulse.chat import preferences, answer


class ChatTests(unittest.TestCase):
    def test_only_personal_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile.json"
            path.write_text('{"education":{},"rules":["fixed"]}')
            for key in ["rules", "path", "facets", "level", "model", "enrollment_year"]:
                with self.assertRaises(ValueError):
                    preferences({"key": key, "value": "test"}, path)
            preferences({"key": "major", "value": "数学"}, path)
            self.assertEqual(
                json.loads(path.read_bytes()),
                {"education": {"major": "数学"}, "rules": ["fixed"]},
            )

    def test_chat_rejects_unbounded_context(self):
        with self.assertRaises(ValueError):
            answer(None, {"question": "test", "ids": ["id"] * 5})

    def test_interest_preview_and_confirm(self):
        from tests.test_profile import PROFILE, row

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile.json"
            path.write_text(json.dumps(PROFILE))
            old = path.read_bytes()
            change = [dict(key="highest", op="add", group="机器人", value="具身智能")]
            proposal = preferences(change, path, preview=True)
            self.assertEqual(old, path.read_bytes())
            self.assertFalse(row("具身智能", profile=PROFILE)["important"])
            preferences(change, path, revision=proposal["revision"])
            profile = json.loads(path.read_bytes())
            self.assertTrue(row("具身智能", profile=profile)["important"])
            with self.assertRaises(ValueError):
                preferences(
                    [dict(key="major", value="物理")],
                    path,
                    revision=proposal["revision"],
                )
            preferences(
                [dict(key="medium", group="机器人", op="move", value="机器人")], path
            )
            self.assertFalse(
                row("具身智能", profile=json.loads(path.read_bytes()))["important"]
            )
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                preferences(
                    [dict(key="major", value="物理"), dict(key="schema", value="hack")],
                    path,
                )
            self.assertEqual(path.read_bytes(), before)

    def test_interview_from_blank_survives_restart(self):
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / "sub" / "profile.json"
            p = preferences(path=file)
            self.assertEqual(p["education"], {})
            self.assertFalse(file.exists())
            self.assertEqual(p["interview"]["completed"], 0)
            items = [
                {"key": k, "value": v}
                for k, v in dict(
                    university="大学",
                    college="学院",
                    major="数学",
                    grade="研一",
                    degree="硕士研究生",
                    enrollment_year="2030",
                ).items()
            ]
            preferences(items, file)
            self.assertEqual(preferences(path=file)["interview"]["step"], "goals")
            for step in (
                "goals",
                "highest",
                "high",
                "medium",
                "exclusions",
                "registered_projects",
            ):
                p = preferences(path=file, skip=step)
            self.assertIsNone(p["interview"]["step"])
            self.assertEqual(p["highest"], {})

    def test_profile_read_requires_consent(self):
        from unittest.mock import MagicMock, patch
        from seu_pulse.campus_agent import Turn

        with patch(
            "seu_pulse.chat.preferences",
            return_value={"education": {"major": "secret"}},
        ) as prof:
            turn = Turn(MagicMock(), {"question": "你好"})
            self.assertNotIn("secret", str(turn.start()))
            self.assertIn("error", turn.execute("read_profile", {}))
            prof.assert_not_called()
            turn = Turn(MagicMock(), {"question": "你好", "shareProfile": True})
            self.assertIn("secret", str(turn.execute("read_profile", {})))
            turn = Turn(MagicMock(), {"question": "你好", "interview": True})
            with self.assertRaises(ValueError):
                turn.execute("search_notices", {"terms": []})
