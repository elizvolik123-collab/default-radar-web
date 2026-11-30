import json
import re
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch


OFZ_REQUEST = "Хочу купить ОФЗ, не знаю какие, помоги"
OFZ_FOLLOWUP = "не знаю, предложи ты"
CORPORATE_SWITCH = "не хочу ОФЗ, предложи корпоративные облигации"
ISIN = re.compile(r"\bRU[A-Z0-9]{9}\d\b")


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

    def ask(self, question, **view):
        return json.loads(self.registry.registry_chat_request(json.dumps({
            "url": "/api/chat", "body": {**self.view, **view, "question": question}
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

    def test_purchase_conversation_keeps_budget_and_excludes_all_shown_issues(self):
        history, page, seen = [], None, set()
        for i, question in enumerate(("что мне купить", "у меня 10к", "Хочу другие", "иных вариантов нет?",
                                      "а что-нибудь ещё?", "Покажи ещё")):
            answer = self.ask(question, engine="auto", history=history[-4:], purchasePage=page)
            page = answer["purchasePage"]
            issues = {item["id"] for item in answer["related"]}
            self.assertEqual(len(issues), 3)
            self.assertFalse(answer["id"])
            self.assertEqual(answer["asof"][:10], self.view["date"])
            self.assertNotIn("РЖД", answer["text"])
            self.assertTrue(answer["refs"])
            if i:
                self.assertEqual(page["budget"], 10000)
                self.assertRegex(answer["text"], r"10[\s\u202f]*000")
                self.assertIn("23.11.2026", answer["text"])
                self.assertIn("НКД", answer["text"])
                self.assertTrue(any("цена закрытия" in ref["label"] for ref in answer["refs"]))
            if i >= 2:
                self.assertFalse(seen & issues)
            seen |= issues
            self.assertEqual(set(page["shown"]), seen)
            history.append(question)

    def test_purchase_continuations_respect_topic_currency_and_cutoff(self):
        opening = self.ask("что мне купить")
        for question in ("Когда купон по этой бумаге?", "Хочу другие акции", "У меня 10 тысяч долларов"):
            with self.subTest(question=question):
                reply = self.ask(question, history=["что мне купить"], purchasePage=opening["purchasePage"])
                self.assertNotIn("purchasePage", reply)
        self.assertNotIn("purchasePage", self.ask("Хочу другие", id="", date="2026-11-23",
                                                 purchasePage=opening["purchasePage"]))
        self.assertNotIn("purchasePage", self.ask("Хочу другие", history=["Когда купон у РЖД?"]))
        delegated = self.ask("не знаю, предложи ты", history=["что мне купить"], purchasePage=opening["purchasePage"])
        self.assertTrue(delegated["related"])
        self.assertFalse(delegated["text"].endswith("?"))

    def test_budget_can_be_provided_upfront_and_corrected(self):
        opening = self.ask("Подскажи, что можно купить на 10 тысяч рублей?")
        self.assertEqual(opening["purchasePage"]["budget"], 10000)
        changed = self.ask("а если у меня 7,5k", purchasePage=opening["purchasePage"])
        self.assertEqual(changed["purchasePage"]["budget"], 7500)
        self.assertRegex(changed["text"], r"7[\s\u202f]*500")

    def test_switch_from_ofz_to_other_companies_in_the_selected_card(self):
        from credit_data import open_data

        opening = self.ask("что мне купить")
        priced = self.ask("у меня 10к", purchasePage=opening["purchasePage"])
        page = dict(priced["purchasePage"])
        page.pop("asset", None)  # Previous releases used this same state without a category.
        used_ids, issuers = set(page["shown"]), set()
        history = ["что мне купить", "у меня 10к"]
        with closing(self.registry.connect()) as db, closing(open_data()) as market:
            card_issuer = db.execute("SELECT issuer FROM bonds WHERE id=?", (self.view["id"],)).fetchone()[0]
            for question in (CORPORATE_SWITCH, "покажи ещё"):
                result = self.ask(question, purchasePage=page, history=history, engine="auto")
                page = result["purchasePage"]
                self.assertEqual((page["asset"], page["budget"]), ("corporate", 10000))
                self.assertRegex(result["text"], r"10[\s\u202f]*000")
                self.assertFalse(result["id"])
                self.assertIn("24.11.2026", result["text"])
                self.assertTrue(2 <= len(result["related"]) <= 3)
                urls = {ref["url"] for ref in result["refs"]}
                for issue in result["related"]:
                    row = db.execute("SELECT * FROM bonds WHERE id=?", (issue["id"],)).fetchone()
                    self.assertNotIn(row["id"], used_ids)
                    self.assertNotIn(row["issuer"], issuers | {card_issuer})
                    self.assertIn(row["source"], urls)
                    self.assertIn(row["isin"], result["text"])
                    kind = market.execute("SELECT code FROM issue_type WHERE secid=? AND seen<=? "
                                          "ORDER BY seen DESC LIMIT 1", (row["secid"], result["asof"])).fetchone()
                    self.assertIn(kind[0], ("exchange_bond", "corporate_bond"))
                    self.assertGreater(row["maturity"], self.view["date"])
                    used_ids.add(row["id"])
                    issuers.add(row["issuer"])
                history.append(question)
        changed = self.ask("а если у меня 7,5к", purchasePage=page)
        self.assertEqual((changed["purchasePage"]["asset"], changed["purchasePage"]["budget"]), ("corporate", 7500))
        back = self.ask("не хочу корпоративные облигации, предложи ОФЗ", purchasePage=changed["purchasePage"])
        self.assertEqual((back["purchasePage"]["asset"], back["purchasePage"]["budget"]), ("ofz", 7500))
        self.assertTrue(all("ОФЗ" in row["name"] for row in back["related"]))

    def test_corporate_purchase_date_and_request_scope(self):
        from ofz_catalog import _requested_asset, _purchase_words

        for question in ("корпораты вместо ОФЗ", "А можно облигации компаний?", "ОФЗ не хочу, давай корпоративные"):
            self.assertEqual(_requested_asset(_purchase_words(question.lower())), "corporate", question)
        for question in ("что такое корпоративные облигации", "у каких корпоративных облигаций был дефолт",
                         "предложи корпоративные облигации Газпрома", "сравни ОФЗ и корпоративные"):
            self.assertIsNone(_requested_asset(_purchase_words(question.lower())), question)
        result = self.ask(CORPORATE_SWITCH, id="", date="2026-11-23",
                          purchasePage={"asof": "2026-11-24T23:59:59", "asset": "ofz", "budget": 10000})
        self.assertFalse(result["related"])
        self.assertIsNone(result["purchasePage"]["budget"])

    def test_corporate_catalog_preserves_pre_refresh_board_and_price_inputs(self):
        from corporate_catalog import compare_corporate, remember_corporate_catalog

        with closing(sqlite3.connect(":memory:")) as db, closing(self.registry.connect()) as original:
            original.backup(db)
            db.row_factory = sqlite3.Row
            at = "2026-11-24T23:59:59"
            remember_corporate_catalog(db)
            old = compare_corporate(db, at, {}, current_id=self.view["id"], budget=10000)
            issue = old["related"][0]["id"]
            db.execute("UPDATE bonds SET seen='2026-11-30T12:00:00',nominal=200000,primary_board='PACT' WHERE id=?", (issue,))
            remember_corporate_catalog(db)
            self.assertEqual(compare_corporate(db, at, {}, current_id=self.view["id"], budget=10000), old)
            new = compare_corporate(db, "2026-11-30T23:59:59", {}, budget=10000)
            self.assertNotIn(issue, [row["id"] for row in new["related"]])

    def test_budget_excludes_an_issue_with_a_dated_clean_price_above_the_budget(self):
        from corporate_catalog import compare_corporate

        with closing(sqlite3.connect(":memory:")) as db, closing(self.registry.connect()) as original:
            original.backup(db)
            db.row_factory = sqlite3.Row
            at = "2026-11-24T23:59:59"
            original_selection = compare_corporate(db, at, {}, current_id=self.view["id"], budget=10000)
            issue = original_selection["related"][0]["id"]
            db.execute("UPDATE bonds SET nominal=200000 WHERE id=?", (issue,))
            filtered = compare_corporate(db, at, {}, current_id=self.view["id"], budget=10000)
            self.assertNotIn(issue, [item["id"] for item in filtered["related"]])
            self.assertGreaterEqual(len(filtered["related"]), 2)

    def test_historical_purchase_uses_nominal_and_board_known_on_that_date(self):
        from ofz_catalog import compare_ofz, remember_catalog
        at = "2026-11-24T23:59:59"
        with closing(sqlite3.connect(":memory:")) as db, closing(self.registry.connect()) as original:
            original.backup(db)
            db.row_factory = sqlite3.Row
            remember_catalog(db)
            before = compare_ofz(db, at, {}, budget=10000)
            self.assertIn("23.11.2026", before["text"])
            issue = before["related"][0]["id"]
            db.execute("UPDATE bonds SET seen='2026-11-30T12:00:00',nominal=2000,primary_board='PACT' WHERE id=?", (issue,))
            remember_catalog(db)
            self.assertEqual(compare_ofz(db, at, {}, budget=10000), before)

    def test_ofz_followup_returns_distinct_current_issues_with_sources(self):
        from analytics import search

        for issue_context in ("", "RU000A0JXN05"):
            with self.subTest(issue_context=issue_context):
                first = self.ask(OFZ_REQUEST, id=issue_context, specific="1" if issue_context else "")
                self.assertRegex(first["text"], r"(?i)когда|срок|понадоб")
                self.assertFalse(ISIN.search(first["text"]))

                answer = self.ask(OFZ_FOLLOWUP, id=issue_context, specific="1" if issue_context else "",
                                  history=[OFZ_REQUEST])
                text = answer["text"]
                isins = list(dict.fromkeys(ISIN.findall(text)))
                self.assertTrue(2 <= len(isins) <= 3, text)
                self.assertEqual(answer["asof"][:10], "2026-11-24")
                self.assertNotIn(issue_context, isins)
                self.assertNotEqual(answer["mode"], "Реестр Московской биржи")
                self.assertRegex(text, r"(?i)погаш|срок|ставк|дюрац")
                self.assertNotRegex(text, r"(?i)(?:когда|како[йм]|на\s+сколько)[^.!?\n]*(?:понадоб|срок)[^.!?\n]*\?")
                self.assertFalse(text.rstrip().endswith("?"), text)

                maturities = set()
                with closing(self.registry.connect()) as db:
                    for isin in isins:
                        issues = search(db, answer["asof"], query=isin, limit=1)["items"]
                        self.assertTrue(issues, isin)
                        issue = issues[0]
                        self.assertEqual(issue["isin"], isin)
                        self.assertRegex(issue["name"], r"ОФЗ")
                        self.assertEqual(issue["status"], "В обращении")
                        maturity, source = db.execute(
                            "SELECT maturity, source FROM bonds WHERE id=?", (issue["id"],)
                        ).fetchone()
                        self.assertTrue(maturity and maturity > "2026-11-24", (isin, maturity))
                        maturities.add(maturity)
                        citations = [ref for ref in answer["refs"] if ref["url"] == source]
                        self.assertTrue(citations, isin)
                        self.assertRegex(source, r"^https?://")
                self.assertGreaterEqual(len(maturities), 2)

    def test_ofz_catalog_refresh_keeps_the_older_asof_and_later_delisting(self):
        from ofz_catalog import remember_catalog, compare_ofz

        with closing(sqlite3.connect(":memory:")) as db, closing(self.registry.connect()) as original:
            original.backup(db)
            db.row_factory = sqlite3.Row
            remember_catalog(db)
            before = "2026-11-24T23:59:59"
            original_reply = compare_ofz(db, before, {})
            selected = original_reply["related"][0]["id"]
            db.execute("UPDATE bonds SET seen='2026-11-30T12:00:00', traded=0 WHERE id=?", (selected,))
            remember_catalog(db)
            self.assertEqual(compare_ofz(db, before, {})["related"], original_reply["related"])
            self.assertNotIn(selected, {r["id"] for r in compare_ofz(db, "2026-11-30T23:59:59", {})["related"]})

    def test_ofz_followup_requires_a_previous_ofz_request(self):
        coupon_question = "Когда ближайший купон у РЖД?"
        for history in ([], [coupon_question], [OFZ_REQUEST, coupon_question]):
            with self.subTest(history=history):
                answer = self.ask(OFZ_FOLLOWUP, id="", history=history)
                self.assertFalse(any("ОФЗ" in ref["label"] for ref in answer["refs"]))
                isins = set(ISIN.findall(answer["text"]))
                with closing(self.registry.connect()) as db:
                    for isin in isins:
                        matching_ofz = db.execute(
                            "SELECT 1 FROM bonds WHERE isin=? AND name LIKE 'ОФЗ%'", (isin,)
                        ).fetchone()
                        self.assertIsNone(matching_ofz, answer["text"])

    def test_ofz_followup_reports_when_catalog_has_no_eligible_issues(self):
        from analytics import search

        date = "2026-11-23"
        answer = self.ask(OFZ_FOLLOWUP, id="", date=date, history=[OFZ_REQUEST])
        self.assertEqual(answer["asof"][:10], date)
        with closing(self.registry.connect()) as db:
            self.assertFalse(search(db, answer["asof"], query="ОФЗ")["items"])
        self.assertRegex(answer["text"], r"(?i)(?:нет |не нашл|не найден|не удалось|недостаточно|отсутству)")
        self.assertFalse(ISIN.search(answer["text"]))
        self.assertFalse(answer["refs"])
        self.assertFalse(answer["text"].rstrip().endswith("?"), answer["text"])


if __name__ == "__main__":
    unittest.main()
