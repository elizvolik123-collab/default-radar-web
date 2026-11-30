"""Market-wide default lists from the same dated SQLite register as issue cards."""
import json
from contextlib import closing
from datetime import date, timedelta

from analytics import moment
from dialogue import day
from storage import connect, now

PAGE_SIZE = 10

# First take the version of each exchange record visible to the user on that date.
# Then choose the most recent qualifying payment to represent each distinct issue.
ISSUES = """
WITH versions AS (
    SELECT m.*, row_number() OVER (
        PARTITION BY record_id ORDER BY observed DESC
    ) AS version
    FROM moex_defaults m WHERE observed <= :cutoff
), qualifying AS (
    SELECT b.name, b.isin, m.bond, m.kind, m.due, m.status, m.executed, m.url, m.record_id,
           row_number() OVER (
               PARTITION BY m.bond ORDER BY m.due DESC, m.record_id DESC
           ) AS issue_row
    FROM versions m JOIN bonds b ON b.id = m.bond
    WHERE m.version = 1 AND m.due <= :end
      AND (b.issuer = m.inn OR m.inn = '' OR b.issuer NOT GLOB '[0-9]*')
      AND (m.status = :status OR (:status = 'Все' AND m.status IN ('Дефолт','Технический дефолт')))
      AND (:kind = '' OR m.kind = :kind)
      AND ((:start IS NULL AND (nullif(m.executed,'') IS NULL OR m.executed > :end))
           OR (:start IS NOT NULL AND m.due >= :start))
)
SELECT * FROM qualifying WHERE issue_row = 1 ORDER BY due DESC, record_id DESC
"""


def list_defaults(db, request):
    cutoff = moment(request.get("date") or now()[:10], request.get("time"))
    end = cutoff[:10]
    days = int(request.get("days") or 0)
    start = (date.fromisoformat(end) - timedelta(days=days - 1)).isoformat() if days else None
    status = request["status"]
    kind = request.get("kind", "")
    offset = max(0, int(request.get("offset") or 0))
    reply = {"mode": "Реестр Московской биржи", "section": "detail", "id": "", "refs": [],
             "choices": [], "related": [], "asof": cutoff}
    observed = db.execute("SELECT max(observed) FROM moex_defaults WHERE observed <= ?", (cutoff,)).fetchone()[0]
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='registry_checks'").fetchone():
        checked = db.execute("SELECT max(observed) FROM registry_checks WHERE observed <= ?", (cutoff,)).fetchone()[0]
        observed = max(filter(None, (observed, checked)), default=None)
    if not observed:
        return {**reply, "text": f"На {day(end)} в архиве ещё нет снимка реестра Мосбиржи. "
                                "Проверить список выпусков на эту дату не удалось."}

    rows = db.execute(ISSUES, {"cutoff": cutoff, "end": end, "start": start, "status": status, "kind": kind}).fetchall()
    total = len(rows)
    label = "Дефолт и технический дефолт" if status == "Все" else status
    title = f"Реестр Мосбиржи на {day(end)}. Дата доступных данных: {day(observed)}. Статус: {label}."
    if kind:
        title += f" Вид платежа: {kind.lower()}."
    if start:
        title += f" По сроку платежа с {day(start)} по {day(end)}, включая впоследствии исполненные."
    else:
        title += " По этим записям исполнение на дату среза не отмечено."
    if not total:
        return {**reply, "text": title + " В доступном каталоге подходящих выпусков не найдено."}

    more = {"status": status, "kind": kind, "days": days, "offset": total}
    if offset >= total:
        return {**reply, "registryPage": more, "text": f"Все выпуски из этой выборки уже показаны. Всего {total}."}

    page = rows[offset:] if request.get("all") is True else rows[offset:offset + PAGE_SIZE]
    end_index = offset + len(page)
    lines = [title, f"Найдено выпусков: {total}. Показаны {offset + 1}–{end_index}."]
    for index, row in enumerate(page, 1):
        isin = row["isin"] or row["bond"]
        item = f"{offset + index}. {row['name']} · {isin} · {row['kind']}, срок {day(row['due'])} · {row['status']}"
        if start:
            executed = row["executed"]
            item += f" · исполнено {day(executed)}" if executed and executed <= end else " · исполнение не отмечено"
        if row["url"]:
            reply["refs"].append({"url": row["url"], "label": f"Мосбиржа · {row['name']} · {day(row['due'])}"})
            item += f" [{len(reply['refs'])}]"
        lines.append(item)
    more["offset"] = end_index
    if end_index < total:
        lines.append("Напишите «Покажи ещё», чтобы увидеть следующие выпуски.")
    return {**reply, "text": "\n\n".join(lines), "registryPage": more}


def registry_request(raw):
    with closing(connect()) as db:
        return json.dumps(list_defaults(db, json.loads(raw)), ensure_ascii=False)


def _archived_breach(question):
    import re

    return bool(re.search(
        r"дефолт|просроч|невыплат|неисполн|неуплат|задерж|сорвал\w*|пропустил\w*|нарушил\w*"
        r"|не\s+(?:исполн\w*|погаси\w*|заплати\w*|выплати\w*|внес\w*|перечисли\w*|рассчита\w*"
        r"|перевел\w*|дождал\w*.{0,30}(?:денег|платеж\w*|выплат\w*|купон\w*)"
        r"|смог\w*\s+(?:погаси\w*|заплати\w*|выплати\w*))", question,
    ))


def _market_scope_hint(question):
    import re

    return bool(re.search(
        r"\b(?:по\s+(?:всему\s+)?рынку|на\s+рынке|кто|у\s+кого|реестр\w*|бумаги|бумаг|бумагам|"
        r"облигаци[ийям]|облигациям|выпуски|выпусков|выпускам|бонд[ыаовм]+|эмитент[ыовам]+|"
        r"заемщик[иовам]+|займ[ыаовм]+|компани[ийям]|должник[иовам]+)\b", question,
    ))


def _registry_scope(db, body, question):
    import re
    from dialogue import targets

    if body.get("choice_id") or body.get("trend_key") or targets(question, []):
        return None
    q = question.casefold().replace("ё", "е")
    if re.search(
        r"\b(?:риск\w*|вероятност\w*|прогноз\w*|гипотетическ\w*|если|могут|могла|может ли)\b"
        r"|что\s+(?:такое|значит)|чем\s+отлич|в чем разниц|определение|как\s+(?:понять|распозна|провер)"
        r"|\b(?:эт\w*|данн\w*|выбранн\w*|открыт\w*|мо[йяюеи])\s+(?:выпуск|облигаци|бумаг|эмитент)"
        r"|\b(?:у\s+(?:облигации|бумаги|выпуска)\s+(?:был|есть)|как(?:ая|ой)\s+(?:облигаци|бумаг|выпуск))"
        r"|^(?:а\s+)?(?:был\s+ли\s+дефолт|была\s+ли\s+просрочка|случился\s+ли\s+дефолт)[.!?\s]*$"
        r"|\b(?:дошл[аои]?|поступил[аи]?|пришл[аои]?)\s+ли\b|\bчто\s+(?:там\s+)?с\s+(?:платеж\w*|купон\w*|выплат\w*)"
        r"|^(?:а\s+)?(?:они|он[ао]?|у\s+них|у\s+него|по\s+ним|по\s+ней)\b"
        r"|\b(?:не\s+(?:показывай|давай|перечисляй|пиши|включай|дефолт)|без\s+дефолт|кроме)"
        r"|\b(?:б[оo][-\s]*\d|\d{3}[pр][-\s]*\d|\d{10,12}\b)", q,
    ):
        return None

    continuation = re.search(
        r"^(?:а\s+)?(?:(?:покажи|перечисли|дай|выведи|выведешь|а можно)\s+(?:мне\s+)?)?"
        r"(?:еще(?:\s+(?:записи|строки|выпуски|бумаги|примеров))?|дальше|продолж[аи]\w*(?:\s+(?:список|перечень|выдачу))?"
        r"|следующ\w*\s+(?:страниц\w*|десят\w*|порци\w*)|что\s+дальше\s+по\s+списку"
        r"|есть\s+еще\s+что[- ]нибудь|что[- ]нибудь\s+еще\s+остал\w*)[.!?\s]*$", q,
    )
    page = body.get("registryPage")
    if continuation:
        if not isinstance(page, dict):
            return None
        status = page.get("status")
        kind = page.get("kind", "")
        days = page.get("days", 0)
        offset = page.get("offset", 0)
        if (status in ("Дефолт", "Технический дефолт", "Все") and kind in ("", "Купон")
                and type(days) is int and 0 <= days <= 999 and type(offset) is int and offset >= 0):
            return {"status": status, "kind": kind, "days": days, "offset": offset}
        return None

    # A payment topic alone could also describe timely or completed payments.
    if not _archived_breach(q) and re.search(
        r"\b(?:вовремя|в\s+срок|своевременн\w*|(?:выплат|оплат|заплат|погас)ил[аи]?|"
        r"рассчитал(?:ся|ись|ась)|выплачен[оаы]?|погашен[оаы]?)\b", q,
    ):
        return None
    if re.search(r"\b(?:почему|причин\w*|как\s+часто|сколько\s+раз)\b|\bкто\s+выпустил", q):
        return None

    # Prefer an exact name in the question even if the planner misses it.
    words = ' ' + ' '.join(re.findall(r"\w+", q)) + ' '
    for (name,) in db.execute("SELECT name FROM issuers"):
        label = name.casefold().replace("ё", "е")
        label = re.sub(
            r"^(?:(?:публичное|открытое|закрытое) )?акционерное общество\s+"
            r"|^общество с ограниченной ответственностью\s+|^(?:пао|оао|зао|ао|ооо)\s+", "", label,
        )
        label = ' '.join(re.findall(r"\w+", label))
        if len(label) >= 3 and f" {label} " in words:
            return None

    period = re.search(
        r"\bза\s+(?:последн\w+\s+)?(?:(\d{1,3}|одну|один|две|два|три)\s+)?"
        r"(день|дня|дней|недел[юьи]|недель|месяц(?:а|ев)?|год[а]?|лет)\b", q,
    )
    days = 0
    if period:
        count, unit = period.groups()
        count = int(count) if count and count.isdigit() else {"две": 2, "два": 2, "три": 3}.get(count, 1)
        days = count * (7 if unit.startswith("недел") else 30 if unit.startswith("месяц") else
                        365 if unit.startswith("год") or unit == "лет" else 1)
        if not 1 <= days <= 999:
            return None
        q = q[:period.start()] + q[period.end():]
    # Calendar intervals and other dates need the normal question handling.
    if re.search(r"\b\d{1,4}[-./]\d{1,2}|\b\d{1,2}\s+(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\b"
                 r"|\b(?:за|в|с)\s+(?:прошл\w*|позапрошл\w*|январ\w*|феврал\w*|март\w*|апрел\w*|май|мае|июн\w*|июл\w*|август\w*|сентябр\w*|октябр\w*|ноябр\w*|декабр\w*|\d{4}\s+год\w*)\b"
                 r"|\b(?:вчера|позавчера|на\s+сегодня|за\s+последн\w*)\b", q):
        return None

    kind = "Купон" if re.search(r"купон|процент\w*\s+(?:по|держател)|процентн\w*\s+(?:платеж|выплат)", q) else ""
    technical = re.search(r"тех(?:ническ\w*\s+|[.\s]+)дефолт|дефолт\w*\s+техническ", q)
    both_statuses = re.search(r"дефолт\w*\s+(?:и|или)\s+тех|техн\w*\s+и\s+(?:обычн|пол?н)|техн\w*\s+дефолт\w*\s+(?:и|или)\s+(?:обычн\w*\s+)?дефолт", q)
    status = "Все" if both_statuses or "дефолт" not in q else "Технический дефолт" if technical else "Дефолт"
    all_rows = bool(re.search(r"\b(?:все|всех|весь|всю|полн(?:ый|ую|ое|ого)|целиком|полностью|"
                              r"без\s+(?:разбиения|пропусков))\b", q)
                    or (re.search(r"\bдо\s+конца\b", q)
                        and re.search(r"\b(?:список|перечень|подборк\w*|выдач\w*)\b", q)))
    return {"status": status, "kind": kind, "days": days, "offset": 0, "all": all_rows}


def _register_from_plan(question, plan, filters):
    import re
    from dialogue import targets

    queries, topics = plan
    # The archive planner can return a common word also found inside a legal name.
    generic = (r"(?:[\s-]*(?:рын\w*|облигаци\w*|долгов\w*|бумаг\w*|бонд\w*|"
               r"эмитент\w*|участник\w*|компани\w*|заемщик\w*|займ\w*|держател\w*|выпуск\w*|мосбирж\w*))+")
    named = [term for term in targets(question, queries)
             if not re.fullmatch(generic, term.casefold().replace("ё", "е"))]
    return (filters is not None and "исполнение" in topics
            and not {"термин", "риск", "календарь"}.intersection(topics)
            and not named)


def _host_request(endpoint, operation, prompt):
    from js import XMLHttpRequest

    xhr = XMLHttpRequest.new()
    xhr.open("POST", endpoint, False)
    xhr.timeout = 65000
    xhr.setRequestHeader("Content-Type", "application/json")
    xhr.send(json.dumps({"operation": operation, "input": json.loads(prompt)}, ensure_ascii=False))
    if xhr.status != 200:
        raise OSError(f"HTTP {xhr.status}")
    reply = json.loads(str(xhr.responseText))
    model = reply.get("model")
    if not isinstance(reply.get("output"), dict) or not isinstance(model, str):
        raise ValueError("Некорректный ответ модели")
    if reply.get("provider") != "Yuki" or not model.startswith("Yuki / "):
        raise ValueError("Неизвестный провайдер")
    return reply["output"], model


def registry_chat_request(raw):
    from browser_api import dispatch
    from dialogue import archive_plan, live_answer, typed_plan
    from market_api import context
    import dialogue

    req = json.loads(raw)
    body = req["body"]
    question = body["question"].strip()[:2000]
    with closing(connect()) as db:
        history = body.get("history") or []
        prior = history[-1] if history else ""
        pick_step = getattr(dialogue, "ofz_pick_step", None)
        if pick_step and not body.get("choice_id") and not body.get("trend_key"):
            import ofz_catalog
            purchase = getattr(ofz_catalog, "purchase_reply", None)
            reply = purchase(db, body, question, prior) if purchase else None
            if reply is None and pick_step(question, prior):
                previous = [{"role": "user", "content": text} for text in history[-4:]]
                reply = live_answer(db, context(body), question, previous, saved_plan=([], []),
                                    mode_label="Поиск по опубликованным данным")
            if reply is not None:
                return json.dumps(reply, ensure_ascii=False, allow_nan=False)
        filters = _registry_scope(db, body, question)
        if filters is None:
            return dispatch(raw)

        def result(filters):
            return list_defaults(db, {"date": body.get("date"), "time": body.get("time"), **filters})

        if "all" not in filters:
            return json.dumps(result(filters), ensure_ascii=False, allow_nan=False)

        previous = [{"role": "user", "content": str(v)[:400]} for v in body.get("history", [])[-4:]]
        endpoint = req.get("groq_endpoint") if body.get("mode") != "demo" and body.get("engine") != "archive" else None
        plan_output = model = None

        def generate(system, prompt, schema, max_tokens):
            nonlocal plan_output, model
            if "queries" in schema["properties"]:
                if plan_output is None:
                    plan_output, model = _host_request(endpoint, "plan", prompt)
                return plan_output
            answer, model = _host_request(endpoint, "answer", prompt)
            return answer

        if endpoint:
            try:
                # The planner sees the same contract as standard chat. The current card is
                # omitted for an independently scoped market question.
                plan = typed_plan(question, previous, "", generate)
            except Exception:
                endpoint = None
        if not endpoint:
            plan = archive_plan(db, question, previous)
        q = question.casefold().replace("ё", "е")
        registry_plan = plan
        # A calendar prediction cannot override an explicit description of a missed
        # market-wide payment. Keep named issuers on the normal issue route.
        if _market_scope_hint(q) and _archived_breach(q):
            registry_plan = (plan[0], ["исполнение"])

        if _register_from_plan(question, registry_plan, filters):
            reply = result(filters)
        elif not endpoint:
            reply = live_answer(db, context(body), question, previous, saved_plan=plan,
                                mode_label="Поиск по опубликованным данным")
        else:
            try:
                reply = live_answer(db, context(body), question, previous, mode_label="Данные радара", generate=generate)
                if model:
                    reply["mode"] = model
            except Exception as exc:
                message = ("Суточный лимит запросов к Yuki исчерпан." if isinstance(exc, OSError) and str(exc) == "HTTP 429"
                           else "Ответ Yuki получить не удалось. Попробуйте повторить вопрос.")
                reply = {"id": body.get("id", ""), "mode": "Ошибка запроса", "text": message,
                         "section": "detail", "choices": [], "refs": [], "related": []}
        return json.dumps(reply, ensure_ascii=False, allow_nan=False)

