import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch


class RegisterDialogueTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parent
        snapshot = tempfile.TemporaryDirectory()
        cls.addClassCleanup(snapshot.cleanup)
        with zipfile.ZipFile(root / "market.zip") as archive:
            archive.extractall(snapshot.name)
        sys.path.insert(0, snapshot.name)
        cls.addClassCleanup(sys.path.remove, snapshot.name)
        import registry_chat
        cls.registry = registry_chat

    def setUp(self):
        self.view = {"date": "2026-11-24", "mode": "live", "engine": "archive",
                     "id": "RU000A0JXQ44", "section": "detail"}

    def ask(self, question):
        return json.loads(self.registry.registry_chat_request(json.dumps({
            "url": "/api/chat", "body": {**self.view, "question": question}
        })))

    def test_explicit_all_and_continuation_use_the_same_dated_rows(self):
        def lookup(**options):
            return json.loads(self.registry.registry_request(json.dumps({
                **self.view, "status": "Дефолт", **options
            })))
        first = lookup()
        second = lookup(offset=first["registryPage"]["offset"])
        full = lookup(all=True)
        self.assertGreater(len(full["refs"]), 20)
        self.assertEqual(full["refs"][:20], first["refs"] + second["refs"])
        self.assertEqual(len({r["label"] for r in full["refs"]}), len(full["refs"]))
        self.assertEqual(len(full["refs"]), full["registryPage"]["offset"])
        self.assertFalse(lookup(offset=full["registryPage"]["offset"])["refs"])

    def test_conversational_market_request_from_an_issue_card(self):
        answer = self.ask("По каким займам инвесторы так и не дождались своих денег, покажешь подборку?")
        self.assertEqual(answer["mode"], "Реестр Московской биржи")
        self.assertEqual(answer["asof"][:10], self.view["date"])
        self.assertEqual(len(answer["refs"]), 10)

    def test_planner_can_select_the_register_without_a_template(self):
        body = {**self.view, "engine": "auto",
                "question": "Перечисли тех, кто оставил инвесторов с пустыми руками."}
        request = {"url": "/api/chat", "body": body, "groq_endpoint": "test"}
        plan = {"queries": [], "topics": ["исполнение"]}
        with patch.object(self.registry, "_host_request", return_value=(plan, "test")) as service:
            answer = json.loads(self.registry.registry_chat_request(json.dumps(request)))
        self.assertEqual([call.args[1] for call in service.call_args_list], ["plan"])
        self.assertEqual(answer["mode"], "Реестр Московской биржи")
        self.assertEqual(len(answer["refs"]), 10)

    def test_calendar_prediction_does_not_override_an_explicit_missed_payment(self):
        body = {**self.view, "engine": "auto",
                "question": "Подскажи, по каким займам инвесторы так и не дождались своих денег, покажешь подборку?"}
        request = {"url": "/api/chat", "body": body, "groq_endpoint": "test"}
        # This is the actual plan returned by the hosted model for this wording.
        plan = {"queries": [], "topics": ["календарь"]}
        with patch.object(self.registry, "_host_request", return_value=(plan, "test")) as service:
            answer = json.loads(self.registry.registry_chat_request(json.dumps(request)))
        self.assertEqual([call.args[1] for call in service.call_args_list], ["plan"])
        self.assertEqual(answer["mode"], "Реестр Московской биржи")
        self.assertEqual(len(answer["refs"]), 10)

    def test_selected_issue_and_risk_questions_keep_their_scope(self):
        for question in ("По этой бумаге уже выплатили купон?", "Есть риск дефолта у РЖД?"):
            with self.subTest(question=question):
                self.assertNotEqual(self.ask(question)["mode"], "Реестр Московской биржи")


if __name__ == "__main__":
    unittest.main()
