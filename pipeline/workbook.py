"""Reads the Excel workbook and checks it on its own, before any shapes are involved.

The tabs of districts are described in settings.json under "sources". Three kinds:
  nuts     one row per NUTS region, matched by code (a shorter code takes every region that starts with it).
           A row whose LAND is the split marker ("parsed") is divided further in a tab of kind "split".
  country  one row per whole country outside NUTS, matched by its ISO code.
  split    one row per local unit of a divided NUTS region: the NUTS code, the unit's local code and its state.
"""
from collections import Counter

import openpyxl

COMMON = ["COUNTRY", "DISTRICT", "POPULATION", "AREA", "LAND"]
DEFAULT_CODE = {"nuts": "NUTS", "country": "ISO", "split": "LOCAL CODE"}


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


def code_text(value, digits=0):
    """A code as text: Excel may hold 404, 404.0 or '054'."""
    if isinstance(value, float) and value == int(value):
        value = int(value)
    text = str(value).strip()
    return text.zfill(digits) if digits and text.isdigit() else text


def read(path, sources):
    """Return (states, districts, parsed, errors). Totals are added up here, not taken from Excel's cache.

    parsed: {NUTS code: row} for the NUTS regions that a split tab divides.
    """
    errors = []
    book = openpyxl.load_workbook(path, data_only=True)
    states = {}
    for n, r in _rows(book, "summary", ["ID", "CODE", "LAND", "LOCAL NAME", "CAPITAL"], errors):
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

    districts, parsed, country_tab = {}, {}, {}
    for number, source in enumerate(sources):
        sheet, kind = source["sheet"], source.get("kind", "nuts")
        code_column = source.get("code_column", DEFAULT_CODE[kind])
        parent_column = source.get("parent_column", "NUTS3")
        columns = COMMON + [code_column] + ([parent_column] if kind == "split" else [])
        for n, r in _rows(book, sheet, columns, errors):
            where = f"{sheet} row {n}"
            if r[code_column] is None or (kind == "split" and r[parent_column] is None):
                errors.append(f"{where}: the code is empty.")
                continue
            if kind == "split":
                parent = code_text(r[parent_column])
                local = code_text(r[code_column], source.get("countries", {}).get(parent[:2], {}).get("digits", 0))
                code = f"{parent}-{local}"
            else:
                parent, local, code = None, None, code_text(r[code_column])
            if code in districts or code in parsed:
                first = districts[code]["where"] if code in districts else parsed[code]["where"]
                errors.append(f"{where}: code {code} already appears in {first}.")
                continue
            for column in ("POPULATION", "AREA"):  # an area of 0 is allowed: the Vatican rounds to 0 km²
                if not isinstance(r[column], (int, float)) or r[column] < 0 or (column == "POPULATION" and not r[column]):
                    errors.append(f"{where}: {column} of {code} is '{r[column]}', not a positive number.")
                    r[column] = 0
            name = r["DISTRICT"] or code
            if kind == "country" and name.lower() == "entire country":
                name = r["COUNTRY"] or code
            if kind == "nuts" and source.get("split_marker") and str(r["LAND"]).lower() == source["split_marker"].lower():
                parsed[code] = {"name": name, "country": r["COUNTRY"], "population": r["POPULATION"],
                                "area": r["AREA"], "where": where, "units": []}
                continue
            if r["LAND"] not in states:
                errors.append(f"{where}: {code} points to state '{r['LAND']}', which is not in summary.")
                continue
            if kind != "split" and country_tab.setdefault(r["COUNTRY"], sheet) != sheet:
                errors.append(f"{where}: {r['COUNTRY']} is already in tab '{country_tab[r['COUNTRY']]}'. "
                              "Remove it from one of the two tabs.")
            state = states[int(r["LAND"])]
            state["area"] += r["AREA"]
            state["population"] += r["POPULATION"]
            state["districts"].append(code)
            districts[code] = {"name": name, "country": r["COUNTRY"], "state": int(r["LAND"]),
                               "population": r["POPULATION"], "area": r["AREA"], "source": number,
                               "kind": kind, "parent": parent, "local": local, "where": where}

    for code, d in districts.items():  # every unit of a split tab belongs to a NUTS row marked for splitting
        if d["kind"] == "split":
            if d["parent"] in parsed:
                parsed[d["parent"]]["units"].append(code)
            else:
                errors.append(f"{d['where']}: {d['parent']} is not marked '{_marker(sources)}' in the NUTS tab, "
                              f"so {d['name']} cannot be cut out of it.")
    for code, p in parsed.items():
        if not p["units"]:
            errors.append(f"{p['where']}: {code} ({p['name']}) is marked '{_marker(sources)}', "
                          "but no row of the sub-NUTS tab divides it.")
    for key, state in states.items():
        if not state["districts"]:
            errors.append(f"State {key} ({state['name']}) has no districts.")
    for name, count in Counter(s["name"] for s in states.values()).items():
        if count > 1:
            errors.append(f"The state name {name} is used {count} times.")
    return states, districts, parsed, errors


def _marker(sources):
    return next((s["split_marker"] for s in sources if s.get("split_marker")), "parsed")
