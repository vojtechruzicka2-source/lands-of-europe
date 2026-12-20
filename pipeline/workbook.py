"""Reads the Excel workbook and checks it on its own, before any shapes are involved."""
from collections import Counter

import openpyxl

STATE_COLUMNS = ["ID", "CODE", "LAND", "LOCAL NAME", "CAPITAL"]
DISTRICT_COLUMNS = ["COUNTRY", "NUTS", "DISTRICT", "POPULATION", "AREA", "LAND"]


def _rows(book, sheet, columns, errors):
    """Yield (row number, {column: value}) for a tab, finding columns by their heading."""
    if sheet not in book.sheetnames:
        errors.append(f"The workbook has no tab called '{sheet}'.")
        return
    rows = book[sheet].iter_rows(values_only=True)
    head = [str(c).strip().upper() if c is not None else "" for c in next(rows, ())]
    missing = [c for c in columns if c not in head]
    if missing:
        errors.append(f"Tab '{sheet}' is missing the column(s) {', '.join(missing)}.")
        return
    at = {c: head.index(c) for c in columns}
    for n, row in enumerate(rows, 2):
        record = {c: _tidy(row[i]) if i < len(row) else None for c, i in at.items()}
        if any(v is not None for v in record.values()):
            yield n, record


def _tidy(value):
    if isinstance(value, str):
        return " ".join(value.split()) or None  # also removes the non-breaking spaces in some names
    return value


def read(path, sources):
    """Return (states, districts, errors). Totals are added up here, not taken from Excel's cache."""
    errors = []
    book = openpyxl.load_workbook(path, data_only=True)
    states = {}
    for n, r in _rows(book, "summary", STATE_COLUMNS, errors):
        key = r["ID"]
        if not isinstance(key, (int, float)) or int(key) != key:
            errors.append(f"summary row {n}: ID '{key}' is not a whole number.")
            continue
        key = int(key)
        if key in states:
            errors.append(f"summary row {n}: ID {key} is used twice.")
        if not r["LAND"] or not r["CAPITAL"]:
            errors.append(f"summary row {n}: LAND or CAPITAL is empty.")
            continue
        states[key] = {"name": r["LAND"], "local": r["LOCAL NAME"], "capital": r["CAPITAL"],
                       "area": 0, "population": 0, "districts": []}
    districts, country_tab = {}, {}
    for number, source in enumerate(sources):
        sheet = source["sheet"]
        for n, r in _rows(book, sheet, DISTRICT_COLUMNS, errors):
            where, code = f"{sheet} row {n}", r["NUTS"]
            if code is None:
                errors.append(f"{where}: the code is empty.")
                continue
            code = str(code)
            if code in districts:
                errors.append(f"{where}: code {code} already appears in {districts[code]['where']}.")
                continue
            for column in ("POPULATION", "AREA"):
                if not isinstance(r[column], (int, float)) or r[column] <= 0:
                    errors.append(f"{where}: {column} of {code} is '{r[column]}', not a positive number.")
                    r[column] = 0
            if r["LAND"] not in states:
                errors.append(f"{where}: {code} points to state '{r['LAND']}', which is not in summary.")
                continue
            if country_tab.setdefault(r["COUNTRY"], sheet) != sheet:
                errors.append(f"{where}: {r['COUNTRY']} is already in tab '{country_tab[r['COUNTRY']]}'. "
                              "Remove it from one of the two tabs.")
            state = states[int(r["LAND"])]
            state["area"] += r["AREA"]
            state["population"] += r["POPULATION"]
            state["districts"].append(code)
            districts[code] = {"name": r["DISTRICT"] or code, "country": r["COUNTRY"], "state": int(r["LAND"]),
                               "population": r["POPULATION"], "area": r["AREA"], "source": number, "where": where}
    for key, state in states.items():
        if not state["districts"]:
            errors.append(f"State {key} ({state['name']}) has no districts.")
    for name, count in Counter(s["name"] for s in states.values()).items():
        if count > 1:
            errors.append(f"The state name {name} is used {count} times.")
    return states, districts, errors
