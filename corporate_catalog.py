"""Dated examples of ruble-denominated corporate bonds from the MOEX catalog."""
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
import re
from sqlite3 import Row
from typing import NamedTuple
from urllib.parse import quote, urlsplit

from ofz_catalog import _amount, _RUBLES


_BOARD = "TQCB"
_COMPANY = re.compile(r"^(?:(?:публичное|непубличное|закрытое|открытое)\s+)?акционерное\s+общество\b"
                      r"|^общество\s+с\s+ограниченной\s+ответственностью\b|^(?:пао|оао|зао|ао|ооо)\b", re.I)
_FIELDS = "id, seen, isin, secid, name, short, issuer, issuer_name, inn, maturity, source, traded, currency, nominal, primary_board"
_CURRENT = """SELECT b.id, b.seen, b.isin, b.secid, b.name, b.short, b.issuer, i.name AS issuer_name,
    i.inn, b.maturity, b.source, b.traded, b.currency, b.nominal, b.primary_board
    FROM bonds b JOIN issuers i ON i.id=b.issuer WHERE b.seen IS NOT NULL"""


def _has_history(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='corporate_catalog_history'").fetchone() is not None


def remember_corporate_catalog(db):
    """Keep dated terms and subsequent board/status changes before refreshing bonds."""
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS corporate_catalog_history (
            id TEXT, seen TEXT, isin TEXT, secid TEXT, name TEXT, short TEXT, issuer TEXT, issuer_name TEXT,
            inn TEXT, maturity TEXT, source TEXT, traded INTEGER, currency TEXT, nominal REAL,
            primary_board TEXT, PRIMARY KEY (id, seen))""")
        db.execute(f"""INSERT OR REPLACE INTO corporate_catalog_history ({_FIELDS}) {_CURRENT}
            AND (b.primary_board=? OR EXISTS (SELECT 1 FROM corporate_catalog_history h WHERE h.id=b.id))""", (_BOARD,))


def _snapshots(db, at):
    observations = f"SELECT *, 0 AS archived FROM ({_CURRENT})"
    if _has_history(db):
        observations += f" UNION ALL SELECT {_FIELDS}, 1 FROM corporate_catalog_history"
    return db.execute(f"""WITH snapshots AS ({observations}), latest AS (
        SELECT *, row_number() OVER (PARTITION BY id ORDER BY seen DESC, archived) AS version
        FROM snapshots WHERE seen<=?)
        SELECT {_FIELDS} FROM latest WHERE version=1""", (at,)).fetchall()


def _exchange_data(db, at):
    from credit_data import DB, open_data

    market_day = date.fromisoformat(at[:10])
    last = market_day if at.endswith("23:59:59") else market_day - timedelta(days=1)
    first, last = (last - timedelta(days=7)).isoformat(), last.isoformat()
    if not DB.is_file():
        return {}, {}, {}, {}
    with closing(open_data()) as market:
        tables = {r[0] for r in market.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "issue_type" not in tables:
            return {}, {}, {}, {}
        types = {row[0]: row[1] for row in market.execute("""WITH dated AS (
            SELECT secid, code, row_number() OVER (PARTITION BY secid ORDER BY seen DESC) AS version
            FROM issue_type WHERE seen<=?) SELECT secid, code FROM dated WHERE version=1""", (at,))}
        terms = {}
        if "terms" in tables:
            for row in market.execute("""SELECT * FROM terms WHERE board=? AND seen BETWEEN ? AND ?
                ORDER BY seen""", (_BOARD, at[:10] + "T00:00:00", at)):
                terms[row["bond"]] = dict(row)
        closes = {}
        if "daily" in tables:
            for row in market.execute("""SELECT secid, day, price FROM daily
                WHERE board=? AND day BETWEEN ? AND ? AND price>0 AND trades>0 ORDER BY day""",
                                      (_BOARD, first, last)):
                closes[row["secid"]] = (row["day"], row["price"])
    stored_quotes = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='quotes'").fetchone():
        for row in db.execute("""SELECT bond, day, price FROM quotes
            WHERE board=? AND day BETWEEN ? AND ? AND price>0 AND trades>0
              AND currency IN ('RUB','SUR','RUR') ORDER BY day""", (_BOARD, first, last)):
            stored_quotes[row["bond"]] = (row["day"], row["price"])
    return types, terms, closes, stored_quotes


def _moex_source(url):
    try:
        parsed = urlsplit(url or "")
    except ValueError:
        return False
    return parsed.scheme == "https" and parsed.hostname in {"iss.moex.com", "www.moex.com", "moex.com"}


def _owner(row):
    return row["inn"] or row["issuer"]


def _active_defaults(db, at):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='moex_defaults'").fetchone():
        return set()
    return {(row[0], row[1] or "") for row in db.execute("""WITH issues AS (
        SELECT bond, inn, due, status, executed, row_number() OVER (
            PARTITION BY record_id ORDER BY observed DESC) AS version FROM moex_defaults WHERE observed<=?)
        SELECT bond, inn FROM issues WHERE version=1 AND due<=? AND status IN ('Дефолт','Технический дефолт')
          AND (nullif(executed,'') IS NULL OR executed>?)""", (at, at[:10], at[:10]))}


def _clean_cost(row, close):
    if not close:
        return None
    nominal, price = _amount(row["nominal"]), _amount(close[1])
    return price * nominal / Decimal(100) if nominal and price else None


def _lot_cost(row, close, clean, terms, analysis_day):
    if clean is None or close[0] != analysis_day or row["seen"][:10] != analysis_day or not terms:
        return None
    if (terms.get("settlement_currency") not in _RUBLES or (terms.get("settle") or "") < analysis_day
            or not _moex_source(terms.get("source"))):
        return None
    accrued, lot_size = map(_amount, (terms.get("accrued"), terms.get("lot_size")))
    if not (lot_size and accrued is not None and lot_size == lot_size.to_integral_value()):
        return None
    return (clean + accrued) * lot_size, int(lot_size)


class _Candidate(NamedTuple):
    row: Row
    close: tuple[str, float] | None
    clean: Decimal | None
    lot: tuple[Decimal, int] | None
    days: int


def compare_corporate(db, at, base, *, budget=None, exclude_ids=(), current_id=""):
    from dialogue import day, num

    if budget is not None:
        budget = _amount(budget)
        if budget is None:
            raise ValueError("Бюджет должен быть суммой в рублях")
    reply = {**base, "id": "", "asof": at, "refs": [], "related": []}
    analysis_day = at[:10]
    start = date.fromisoformat(analysis_day)
    types, terms, exchange_closes, stored_quotes = _exchange_data(db, at)
    rows = _snapshots(db, at) if types else []
    excluded = {str(issue).upper() for issue in exclude_ids}
    context_exclusion = current_id.upper()
    excluded_companies, prior_companies = set(), set()
    context_owner = None
    defaults = _active_defaults(db, at) if rows else set()
    for row in rows:
        keys = {row["id"].upper(), (row["isin"] or "").upper()}
        if context_exclusion and context_exclusion in keys:
            context_owner = _owner(row)
        if keys & excluded:
            prior_companies.add(_owner(row))
        if (row["id"], _owner(row)) in defaults or (row["id"], "") in defaults:
            excluded_companies.add(_owner(row))
    if context_exclusion and context_owner is None:
        row = db.execute("""SELECT i.inn, i.id FROM bonds b JOIN issuers i ON i.id=b.issuer
            WHERE b.id=? OR b.isin=?""", (context_exclusion, context_exclusion)).fetchone()
        if row:
            context_owner = row[0] or row[1]
    if context_owner is not None:
        excluded_companies.add(context_owner)

    candidates, above_budget = [], False
    for row in rows:
        if (row["primary_board"] != _BOARD or types.get(row["secid"]) not in {"corporate_bond", "exchange_bond"}
                or not _COMPANY.search(row["issuer_name"]) or not row["traded"] or row["currency"] not in _RUBLES
                or not row["maturity"] or row["maturity"] <= analysis_day or not row["isin"] or not row["short"]
                or not _moex_source(row["source"]) or _owner(row) in excluded_companies
                or {row["id"].upper(), row["isin"].upper()} & excluded):
            continue
        close = max(filter(None, (exchange_closes.get(row["secid"]), stored_quotes.get(row["id"]))),
                    key=lambda value: value[0], default=None)
        clean = _clean_cost(row, close)
        lot = _lot_cost(row, close, clean, terms.get(row["id"]), analysis_day) if budget is not None else None
        comparable_cost = lot[0] if lot else clean
        if budget is not None and comparable_cost is not None and comparable_cost > budget:
            above_budget = True
            continue
        maturity_days = (date.fromisoformat(row["maturity"]) - start).days
        candidates.append(_Candidate(row, close, clean, lot, maturity_days))

    chosen, used = [], set()
    for target in (365, 1095, 1825):
        remaining = (candidate for candidate in candidates if _owner(candidate.row) not in used)
        item = min(remaining, key=lambda x: (_owner(x.row) in prior_companies,
                                             budget is not None and x.lot is None,
                                             x.clean is None, x.close is None,
                                             abs(x.days - target), x.row["id"]), default=None)
        if item is None:
            break
        chosen.append(item)
        used.add(_owner(item.row))

    if not chosen:
        if not types:
            text = f"На {day(at)} в архиве нет подтверждённых типов выпусков Мосбиржи для подбора корпоративных облигаций."
        elif above_budget:
            text = f"На {day(at)} оставшиеся выпуски превышают бюджет {num(budget)} ₽ по архивным ценам."
        else:
            text = f"На {day(at)} в доступном каталоге нет подходящих новых корпоративных выпусков."
        reply["text"] = text
        return reply

    lines = [f"На {day(at)} для сравнения — рублёвые корпоративные облигации разных эмитентов."]
    if budget is not None:
        incomplete = sum(x.lot is None for x in chosen)
        note = ""
        if incomplete:
            scope = "Для этих выпусков" if incomplete == len(chosen) else "Для части выпусков"
            note = f"{scope} архив не подтверждает полную стоимость лота и количество бумаг в пределах бюджета. "
        lines.append(f"Бюджет {num(budget)} ₽. {note}Архивные цены закрытия могут отличаться от цены покупки. "
                     "Комиссии не учтены.")
    for i, (row, close, clean, lot, _) in enumerate(sorted(chosen, key=lambda x: x.days), 1):
        ref = reply["refs"]
        name = row["name"] or row["short"]
        ref.append({"url": row["source"], "label": f"Мосбиржа · {name}"})
        text = f"{i}. {name} · {row['isin']} · погашение {day(row['maturity'])} [{len(ref)}]."
        if close:
            stamp, price = close
            price_url = f"https://iss.moex.com/iss/history/engines/stock/markets/bonds/boards/{_BOARD}/securities/{quote(row['secid'])}.json?from={stamp}&till={stamp}"
            ref.append({"url": price_url, "label": f"Мосбиржа · закрытие {day(stamp)} · {row['short']}"})
            text += f" Закрытие {day(stamp)} — {num(price)}% [{len(ref)}]"
            if clean is not None:
                text += (f", ориентир {num(round(clean, 2))} ₽ за бумагу без НКД при номинале {num(row['nominal'])} ₽ "
                         f"по данным от {day(row['seen'])}")
            else:
                text += " от номинала"
            text += "."
        if lot:
            ref.append({"url": terms[row["id"]]["source"], "label": f"Мосбиржа · условия расчёта · {row['short']}"})
            text += f" Расчётная стоимость лота ({lot[1]} шт.) с НКД — {num(round(lot[0], 2))} ₽ [{len(ref)}]."
        lines.append(text)
        reply["related"].append({"id": row["id"], "name": name})
    reply["text"] = "\n\n".join(lines)
    return reply
