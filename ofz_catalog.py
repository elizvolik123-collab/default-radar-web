"""Purchase dialogue state and dated OFZ examples from the radar catalogue."""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import re
from urllib.parse import quote


_PICK = re.compile(r"(?=.*\bофз\b)(?=.*(?:купить|куплю|выбр|подб[еи]р|не знаю|помоги|посоветуй))", re.I)
_DELEGATE = re.compile(r"не знаю|не определ|не уверен|затрудняюсь|предложи|посоветуй|на тво[её] усмотрение|выбери сам", re.I)


def pick_step(question, prior):
    if _CORPORATE.search(question):
        return None
    if _PICK.search(question):
        return "start"
    if not _PICK.search(prior):
        return None
    if _DELEGATE.search(question) or re.fullmatch(r"[\s,]*(?:да[, ]+)?сравни(?:\s+(?:их|варианты|офз))?[.!\s]*", question, re.I):
        return "examples"
    if re.search(r"год|позже", question, re.I):
        return "horizon"
    return None


# A purchase turn can name the task, change the budget, or continue the current results.
# Match whole utterances so an explicitly named security or another currency keeps its own route.
_BUY = re.compile(
    r"(?:что|какие|какую|каких)(?:\s+(?:мне|можно|могу|лучше|сейчас|стоит|из|облигаци[йиюя]+|бумаг[уи]?|офз|бонд[ыов]*))*"
    r"\s+(?:купить|взять|выбрать|посоветуешь|предложишь|подойдут)"
    r"|(?:подбери(?:те)?|посоветуй(?:те)?|предложи(?:те)?|помоги\s+(?:подобрать|выбрать))"
    r"(?:\s+мне)?\s+(?:облигаци[июй]|бумаг[иу]|бонды|варианты|выпуски|офз)"
    r"|(?:во?\s+что|куда)\s+(?:мне\s+)?(?:вложить(?:ся)?|инвестировать)(?:\s+деньги)?"
    r"|(?:хочу|хотелось бы)\s+(?:купить|подобрать|выбрать)\s+(?:облигаци[июй]|бумаг[иу]|бонды|офз)"
)
_OTHER = re.compile(r"\b(?:друг(?:ие|их|ую|ой|ое)|ин(?:ые|ых|ую|ой|ое)|альтернатив\w*|еще|дальше|продолж\w*)\b")
_OTHER_WORD = re.compile(
    r"(?:а|ну|мне|ты|я|хочу|лучше|можно|можешь|можете|есть|ли|нет|тогда|пожалуйста|давай(?:те)?|"
    r"покаж\w*|посмотреть|подбер\w*|предлож\w*|посовет\w*|скинь|дай(?:те)?|каки[ех]|что|нибудь|кроме|этих|них|"
    r"вариант\w*|выпуск\w*|облигаци\w*|бумаг\w*|офз|друг\w*|ин(?:ые|ых|ую|ой|ое)|"
    r"альтернатив\w*|еще|дальше|продолж\w*)"
)
_AMOUNT = re.compile(
    r"(?<![\w-])(?P<number>(?:\d{1,3}(?: \d{3})+|\d+)(?:[.,]\d{1,2})?)"
    r"(?:\s*(?P<scale>тыс(?:яч(?:а|и|у)?)?\.?|[кk]|млн|миллион(?:а|ов)?))?"
    r"(?:\s*(?P<rub>₽|руб(?:л(?:ей|я|ь))?\.?|rub))?(?!\w)"
)
_CORPORATE = re.compile(
    r"\b(?:корпоративн\w*(?:\s+(?:облигаци\w*|бумаг\w*|выпуск\w*|бонд\w*))?|корпорат(?:ы|ов|ами)?|"
    r"(?:облигаци\w*|бумаг\w*|выпуск\w*|бонд\w*)\s+(?:других\s+)?компаний)\b", re.I
)
_ASSET = re.compile(r"\b(?P<ofz>офз)\b|" + _CORPORATE.pattern, re.I)
_DECLINE = re.compile(
    r"(?:\b(?:вместо|кроме|без)|\bне(?:\s+(?:хочу|нужны|надо|интересуют|давай|предлагай|показывай|мне|больше|брать|купить|покупать))*)\s*$"
)
_REQUEST_WORDS = frozenset(
    "и но на из не вместо без больше нужны надо интересуют интересны предпочитаю хочу брать покупать "
    "покупку купить выбрать вернемся верни вернись обратно теперь лучше интереснее рассмотрим рассмотрю "
    "показывай предлагай сравнить сравни подберите подскажи подскажите только или тогда бы пожалуйста".split()
)


def _requested_asset(words):
    matches = list(_ASSET.finditer(words))
    if not matches:
        return None
    # Leave questions with an issuer name, an unhandled constraint or a factual topic to normal chat.
    remainder = _ASSET.sub(" ", words)
    if any(w not in _REQUEST_WORDS and not _OTHER_WORD.fullmatch(w) for w in remainder.split()):
        return None
    wanted = set()
    previous_end = 0
    for m in matches:
        before = words[previous_end:m.start()]
        rejected_after = re.match(r"\s+(?:мне\s+)?не (?:нужны|интересуют|хочу)(?=$|\s+(?:а|лучше|давай|предложи|покажи)\b)",
                                  words[m.end():])
        if not rejected_after and not _DECLINE.search(before):
            wanted.add("ofz" if m["ofz"] else "corporate")
        previous_end = m.end() + (rejected_after.end() if rejected_after else 0)
    return wanted.pop() if len(wanted) == 1 else None


def _purchase_words(text):
    return " ".join(re.sub(r"[!?,.:\s]+", " ", text).split())


def _general_purchase(words):
    words = re.sub(r"^(?:(?:а|ну|тогда|подскажи(?:те)?|пожалуйста)\s+)+", "", words)
    words = re.sub(r"\s+(?:сейчас|из облигаций|из офз|пожалуйста)$", "", words)
    return bool(_BUY.fullmatch(words))


def purchase_reply(db, body, question, prior):
    from market_api import context

    text = " ".join(question.casefold().replace("ё", "е").split())
    amount = _AMOUNT.search(text)
    budget = None
    words = _purchase_words(text)
    if amount:
        rest = text[:amount.start()] + " " + text[amount.end():]
        words = re.sub(r"(?:\s+|^)(?:на сумму|на|до|за|в размере)$", "", _purchase_words(rest))
        value = float(amount["number"].replace(" ", "").replace(",", "."))
        scale = amount["scale"] or ""
        if scale:
            value *= 1_000_000 if scale.startswith("м") else 1_000
        if value > 0 and value <= 10**15:
            budget = round(value, 2)

    requested = _requested_asset(words)
    other = bool(_OTHER.search(words) and (requested or all(_OTHER_WORD.fullmatch(w) for w in words.replace("-", " ").split())))
    delegate = bool(re.fullmatch(r"(?:не знаю\s+)?(?:предложи|посоветуй|выбери|подбери)(?:\s+(?:ты|сам[аи]?|варианты))*", words))
    start = _general_purchase(words)
    budget_turn = budget is not None and re.fullmatch(
        r"(?:(?:а|ну|если|тогда|у меня|есть|всего|примерно|около|мой|только|сумма|бюджет|"
        r"располагаю|могу вложить|хочу вложить|будет|максимум)\s*)*", words
    )
    if budget_turn and not words and not (amount["rub"] or amount["scale"]) and re.fullmatch(r"26\d{3}", amount["number"]):
        budget_turn = False  # A bare OFZ series is also five digits.
    # Keep the original explicit OFZ opening and horizon dialogue.
    explicit = pick_step(question, prior)
    if not (start or requested or other or budget_turn or delegate or explicit == "examples"):
        return None
    at = context(body)["at"]
    page = body.get("purchasePage")
    if not isinstance(page, dict) or page.get("asof") != at:
        page = {}
    prior_asset = page.get("asset", "ofz")
    if explicit == "start" and budget is None and not (page and requested == "ofz"):
        return None
    prior_start = bool(_PICK.search(prior) or _general_purchase(_purchase_words(prior.casefold())))
    if not (start or requested or page or prior_start or explicit == "examples"):
        return None
    shown = page.get("shown", [])
    shown = list(dict.fromkeys(i for i in shown if isinstance(i, str))) if isinstance(shown, list) else []
    previous_budget = page.get("budget")
    if budget is None and type(previous_budget) in (int, float) and 0 < previous_budget <= 10**15:
        budget = previous_budget
    base = {"id": "", "asof": at, "mode": "Поиск по опубликованным данным", "section": "detail", "choices": []}
    asset = requested or ("corporate" if prior_asset == "corporate" else "ofz")
    if asset == "corporate":
        from corporate_catalog import compare_corporate
        reply = compare_corporate(db, at, base, budget=budget, exclude_ids=shown if other else (),
                                  current_id=body.get("id", ""))
    else:
        exclude = [*shown, body.get("id", "")] if other else ()
        reply = compare_ofz(db, at, base, budget=budget, exclude_isins=exclude)
    if start and budget is None and reply["related"]:
        reply["text"] += "\n\nКакую сумму планируете вложить? Посмотрю, какие данные о стоимости есть на эту дату."
    reply["purchasePage"] = {"asof": at, "budget": budget, "asset": asset,
                             "shown": list(dict.fromkeys([*shown, *(issue["id"] for issue in reply["related"])]))}
    return reply


# Include even inactive issues so their later status supersedes an earlier active observation.
_HISTORY_FIELDS = "id, seen, isin, short, maturity, source, traded, currency"
_PRICING_FIELDS = {"nominal": "REAL", "secid": "TEXT", "primary_board": "TEXT"}
_CATALOG = """
    SELECT id, seen, isin, short, maturity, source, traded, currency, nominal, secid, primary_board
    FROM bonds WHERE secid GLOB 'SU26[0-9][0-9][0-9]RMFS*' AND seen IS NOT NULL
"""


def _history_columns(db):
    return {row[1] for row in db.execute("PRAGMA table_info(ofz_catalog_history)")}


def remember_catalog(db):
    db.execute("""CREATE TABLE IF NOT EXISTS ofz_catalog_history (
        id TEXT, seen TEXT, isin TEXT, short TEXT, maturity TEXT, source TEXT,
        traded INTEGER, currency TEXT, nominal REAL, secid TEXT, primary_board TEXT, PRIMARY KEY (id, seen))""")
    existing = _history_columns(db)
    for name, kind in _PRICING_FIELDS.items():
        if name not in existing:
            db.execute(f"ALTER TABLE ofz_catalog_history ADD COLUMN {name} {kind}")
    fields = ", ".join((_HISTORY_FIELDS, *_PRICING_FIELDS))
    db.execute(f"INSERT OR REPLACE INTO ofz_catalog_history ({fields}) " + _CATALOG)
    db.commit()


_RUBLES = ("RUB", "SUR", "RUR")


def _amount(value):
    try:
        value = Decimal(str(value))
    except InvalidOperation:
        return None
    return value if value.is_finite() and value >= 0 else None


def _archived_cost(db, at, bond, terms):
    from credit_data import saved_prices

    nominal = _amount(bond["nominal"])
    secid, board = bond["secid"], bond["primary_board"]
    if not nominal or not secid or not board:
        return None
    cost = {"nominal": nominal, "clean": None, "accrued": None, "lot_total": None}
    if (terms and terms.get("board") == board and terms.get("source")
            and terms["seen"][:10] == at[:10] and terms.get("settlement_currency") in _RUBLES
            and (terms.get("settle") or "") >= at[:10]):
        cost["accrued"] = _amount(terms.get("accrued"))
    current_day = date.fromisoformat(at[:10])
    last = current_day if at.endswith("23:59:59") else current_day - timedelta(days=1)
    first = (last - timedelta(days=7)).isoformat()
    last = last.isoformat()
    closes = db.execute("""SELECT day,price,currency FROM quotes
        WHERE bond=? AND board=? AND day BETWEEN ? AND ? AND price>0 AND trades>0
        ORDER BY day DESC LIMIT 1""", (bond["id"], board, first, last)).fetchall()
    closes = [dict(row) for row in closes] + saved_prices(secid, board, first, last)
    latest = max((row for row in closes if _amount(row["price"]) and row.get("trades", 1)
                  and row["day"] <= last and row.get("currency") in (*_RUBLES, None, "")),
                 key=lambda row: row["day"], default=None)
    if not latest:
        return cost
    day = latest["day"]
    url = (f"https://iss.moex.com/iss/history/engines/stock/markets/bonds/boards/{quote(board)}"
           f"/securities/{quote(secid)}.json?from={day}&till={day}")
    clean = _amount(latest["price"]) * nominal / Decimal(100)
    cost.update(day=day, url=url, clean=clean)
    if cost["accrued"] is not None and day == at[:10]:
        lot_size = _amount(terms.get("lot_size"))
        if lot_size and lot_size == lot_size.to_integral_value():
            cost.update(lot_total=(clean + cost["accrued"]) * lot_size, lot_size=int(lot_size))
    return cost


def compare_ofz(db, at, base, *, budget=None, exclude_isins=()):
    from credit_data import bond_terms
    from dialogue import day, num

    if budget is not None:
        budget = _amount(budget)
        if budget is None:
            raise ValueError("Бюджет должен быть суммой в рублях")
    excluded = {str(isin).upper() for isin in exclude_isins}
    start = date.fromisoformat(at[:10])
    observations = f"SELECT *, 0 AS archived FROM ({_CATALOG})"
    history = _history_columns(db)
    if history:
        fields = ", ".join(name if name in history else f"NULL AS {name}" for name in _PRICING_FIELDS)
        observations += f" UNION ALL SELECT {_HISTORY_FIELDS}, {fields}, 1 FROM ofz_catalog_history"
    rows = db.execute(f"""WITH snapshots AS ({observations}), latest AS (
        SELECT *, row_number() OVER (PARTITION BY id ORDER BY seen DESC, archived) AS version
        FROM snapshots WHERE seen<=?)
        SELECT id,isin,short,maturity,source,nominal,secid,primary_board FROM latest
        WHERE version=1 AND traded=1 AND currency IN ('RUB','SUR','RUR') AND maturity>?
          AND isin<>'' AND short<>'' AND source<>'' ORDER BY maturity,id""", (at, start.isoformat())).fetchall()
    # Distinct dates make the time comparison useful even in a small historical catalogue.
    by_date = {}
    over_budget = False
    has_quotes = budget is not None and db.execute("SELECT 1 FROM sqlite_master WHERE name='quotes'").fetchone()
    for row in rows:
        if row["isin"].upper() in excluded or row["id"].upper() in excluded:
            continue
        terms = bond_terms(row["id"], at) if budget is not None else None
        cost = _archived_cost(db, at, row, terms) if has_quotes else None
        lot_total = cost["lot_total"] if cost else None
        if lot_total is not None and lot_total > budget:
            over_budget = True
            continue
        maturity = date.fromisoformat(row["maturity"])
        if maturity not in by_date or (lot_total is not None and by_date[maturity][0] != 0):
            by_date[maturity] = (int(lot_total is None), row, terms, cost)

    def anniversary(years):
        year = start.year + years
        return start.replace(year=year, day=min(start.day, monthrange(year, start.month)[1]))

    def nearest_date(dates, target):
        return min(dates, key=lambda maturity: (by_date[maturity][0], abs(maturity-target), maturity))

    one, three, seven = (anniversary(years) for years in (1, 3, 7))
    chosen, missing = [], []
    for lower, upper, target in ((start, one, one), (one, three, three), (three, date.max, seven)):
        dates = [m for m in by_date if lower < m <= upper]
        if dates:
            nearest = nearest_date(dates, target)
            chosen.append((nearest, *by_date.pop(nearest)[1:]))
        else:
            missing.append(target)
    for target in missing:
        if not by_date:
            break
        nearest = nearest_date(by_date, target)
        chosen.append((nearest, *by_date.pop(nearest)[1:]))
    chosen.sort(key=lambda item: item[0])

    reply = {**base, "id": "", "refs": [], "related": []}
    if not chosen:
        if over_budget:
            reply["text"] = (f"На {day(at)} расчётная стоимость лота превышает бюджет {num(budget)} ₽ "
                             "у всех оставшихся выпусков ОФЗ в этой выборке.")
        elif rows and excluded:
            reply["text"] = (f"На {day(at)} в доступном каталоге больше нет подходящих выпусков рублёвых ОФЗ. "
                             "Уже показанные выпуски исключены.")
        else:
            reply["text"] = f"На {day(at)} в каталоге нет подходящих рублёвых ОФЗ с подтверждённым сроком погашения."
        return reply
    lines = [f"Для сравнения на {day(at)} — рублёвые ОФЗ с постоянным купоном."]
    if budget is not None:
        lines.append(f"Бюджет {num(budget)} ₽. Оценка по цене закрытия может отличаться от цены покупки. "
                     "НКД — накопленный купонный доход. Комиссии брокера и биржи в расчёт не входят.")
        incomplete = sum(cost is None or cost["lot_total"] is None for _, _, _, cost in chosen)
        if incomplete:
            scope = "Для этих выпусков" if incomplete == len(chosen) else "Для части выпусков"
            lines.append(f"{scope} архив не подтверждает полную стоимость лота на дату среза. "
                         "Архивная цена одной бумаги без НКД, где она есть, дана для ориентира. "
                         "Сколько бумаг можно купить на бюджет, для таких выпусков не рассчитано.")
    for i, (maturity, bond, terms, cost) in enumerate(chosen, 1):
        reply["refs"].append({"url": bond["source"], "label": "Мосбиржа · " + bond["short"]})
        line = f"{i}. {bond['short']} · {bond['isin']} — погашение {day(maturity.isoformat())} [{len(reply['refs'])}]"
        if budget is None:
            terms = bond_terms(bond["id"], at)
        terms_ref = None
        if terms and terms["rate"] is not None and terms["source"]:
            label = "Купон и НКД" if cost and cost["accrued"] is not None else "Купон"
            reply["refs"].append({"url": terms["source"], "label": f"{label} · {bond['short']} · {day(terms['seen'])}"})
            terms_ref = len(reply["refs"])
            line += f", купон {num(terms['rate'])}% годовых от номинала [{terms_ref}]"
        if cost:
            line += f". Номинал {num(cost['nominal'])} ₽"
        if cost and cost["clean"] is not None:
            reply["refs"].append({"url": cost["url"], "label": f"Мосбиржа · цена закрытия · {bond['short']} · {day(cost['day'])}"})
            line += f". Цена закрытия {day(cost['day'])} — около {num(cost['clean'])} ₽ за бумагу без НКД [{len(reply['refs'])}]"
        if cost and cost["accrued"] is not None:
            if terms_ref is None:
                reply["refs"].append({"url": terms["source"], "label": f"Мосбиржа · НКД · {bond['short']} · {day(terms['seen'])}"})
                terms_ref = len(reply["refs"])
            line += (f". НКД {num(cost['accrued'])} ₽ за бумагу к расчётам {day(terms['settle'])} "
                     f"по данным от {day(terms['seen'])} [{terms_ref}]")
            if cost["lot_total"] is not None:
                lots = int(budget // cost["lot_total"])
                line += (f". С этим НКД один лот ({cost['lot_size']} шт.) стоил бы около {num(cost['lot_total'])} ₽. "
                         f"По этому ориентиру бюджет покрывает до {lots * cost['lot_size']} шт. ({lots} лот.) до комиссий")
        lines.append(line + ".")
        reply["related"].append({"id": bond["id"], "name": bond["short"]})
    if len(chosen) > 1:
        first, last = chosen[0][1]["short"], chosen[-1][1]["short"]
        lines.append(f"Если деньги могут понадобиться раньше, у {first} ближе дата возврата номинала. "
                     f"У {last} срок длиннее. Если продать до погашения, "
                     "его цена обычно сильнее реагирует на изменение ставок.")
    else:
        scope = "В этой подборке один выпуск. " if budget is not None or excluded else "Для сравнения по сроку на эту дату есть только один выпуск. "
        lines.append(scope +
                     "При продаже до погашения его цена может измениться.")
    reply["text"] = "\n\n".join(lines)
    return reply
