"""Dated catalogue examples for the OFZ purchase dialogue."""
from calendar import monthrange
from datetime import date
import re


_PICK = re.compile(r"(?=.*\bофз\b)(?=.*(?:купить|куплю|выбр|подб[еи]р|не знаю|помоги|посоветуй))", re.I)
_DELEGATE = re.compile(r"не знаю|не определ|не уверен|затрудняюсь|предложи|посоветуй|на тво[её] усмотрение|выбери сам", re.I)


def pick_step(question, prior):
    if _PICK.search(question):
        return "start"
    if not _PICK.search(prior):
        return None
    if _DELEGATE.search(question) or re.fullmatch(r"[\s,]*(?:да[, ]+)?сравни(?:\s+(?:их|варианты|офз))?[.!\s]*", question, re.I):
        return "examples"
    if re.search(r"год|позже", question, re.I):
        return "horizon"
    return None


# Include even inactive issues so their later status supersedes an earlier active observation.
_CATALOG = """
    SELECT id, seen, isin, short, maturity, source, traded, currency
    FROM bonds WHERE secid GLOB 'SU26[0-9][0-9][0-9]RMFS*' AND seen IS NOT NULL
"""


def remember_catalog(db):
    db.execute("""CREATE TABLE IF NOT EXISTS ofz_catalog_history (
        id TEXT, seen TEXT, isin TEXT, short TEXT, maturity TEXT, source TEXT,
        traded INTEGER, currency TEXT, PRIMARY KEY (id, seen))""")
    db.execute("INSERT OR REPLACE INTO ofz_catalog_history " + _CATALOG)
    db.commit()


def compare_ofz(db, at, base):
    from credit_data import bond_terms
    from dialogue import day, num

    start = date.fromisoformat(at[:10])
    observations = _CATALOG
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='ofz_catalog_history'").fetchone():
        observations += " UNION ALL SELECT id,seen,isin,short,maturity,source,traded,currency FROM ofz_catalog_history"
    rows = db.execute(f"""WITH snapshots AS ({observations}), latest AS (
        SELECT *, row_number() OVER (PARTITION BY id ORDER BY seen DESC) AS version
        FROM snapshots WHERE seen<=?)
        SELECT id,isin,short,maturity,source FROM latest
        WHERE version=1 AND traded=1 AND currency IN ('RUB','SUR','RUR') AND maturity>?
          AND isin<>'' AND short<>'' AND source<>'' ORDER BY maturity,id""", (at, start.isoformat()))
    # Distinct dates make the time comparison useful even in a small historical catalogue.
    by_date = {}
    for row in rows:
        by_date.setdefault(date.fromisoformat(row["maturity"]), row)
    def anniversary(years):
        year = start.year + years
        return start.replace(year=year, day=min(start.day, monthrange(year, start.month)[1]))

    one, three, seven = (anniversary(years) for years in (1, 3, 7))
    chosen, missing = [], []
    for lower, upper, target in ((start, one, one), (one, three, three), (three, date.max, seven)):
        dates = [m for m in by_date if lower < m <= upper]
        if dates:
            nearest = min(dates, key=lambda m: (abs(m-target), m))
            chosen.append((nearest, by_date.pop(nearest)))
        else:
            missing.append(target)
    for target in missing:
        if not by_date:
            break
        nearest = min(by_date, key=lambda m: (abs(m-target), m))
        chosen.append((nearest, by_date.pop(nearest)))
    chosen.sort(key=lambda item: item[0])

    reply = {**base, "id": "", "refs": [], "related": []}
    if not chosen:
        reply["text"] = f"На {day(at)} в каталоге нет подходящих рублёвых ОФЗ с подтверждённым сроком погашения."
        return reply
    lines = [f"Для сравнения на {day(at)} — рублёвые ОФЗ с постоянным купоном."]
    for i, (maturity, bond) in enumerate(chosen, 1):
        reply["refs"].append({"url": bond["source"], "label": "Мосбиржа · " + bond["short"]})
        line = f"{i}. {bond['short']} · {bond['isin']} — погашение {day(maturity.isoformat())} [{len(reply['refs'])}]"
        terms = bond_terms(bond["id"], at)
        if terms and terms["rate"] is not None and terms["source"]:
            reply["refs"].append({"url": terms["source"], "label": f"Купон · {bond['short']} · {day(terms['seen'])}"})
            line += f", купон {num(terms['rate'])}% годовых от номинала [{len(reply['refs'])}]"
        lines.append(line + ".")
        reply["related"].append({"id": bond["id"], "name": bond["short"]})
    if len(chosen) > 1:
        first, last = chosen[0][1]["short"], chosen[-1][1]["short"]
        lines.append(f"Если деньги могут понадобиться раньше, у {first} ближе дата возврата номинала. "
                     f"У {last} срок длиннее. Если продать до погашения, "
                     "его цена обычно сильнее реагирует на изменение ставок.")
    else:
        lines.append("Для сравнения по сроку на эту дату есть только один выпуск. "
                     "При продаже до погашения его цена может измениться.")
    reply["text"] = "\n\n".join(lines)
    return reply
