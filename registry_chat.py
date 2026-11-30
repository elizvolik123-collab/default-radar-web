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

    page = rows[offset:offset + PAGE_SIZE]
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

