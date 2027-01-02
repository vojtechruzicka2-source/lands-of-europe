"""Reads the Excel workbook and checks it on its own, before any shapes are involved.

The tabs of districts are described in settings.json under "sources". Three kinds:
  nuts     one row per NUTS region, matched by code (a shorter code takes every region that starts with it).
           A row whose LAND is the split marker ("parsed") is divided further in a tab of kind "split".
  country  one row per country outside NUTS, matched by its ISO code. A country can instead be divided into
           units (a LEVEL other than "entire country"); those rows are matched to a boundary file by name.
           Where settings.json maps a country's unit names to NUTS codes (Serbia's districts), those rows are NUTS
           regions, and rows whose LEVEL is "Municipality of <unit>" divide a unit marked "parsed".
  split    one row per local unit of a divided NUTS region: the NUTS code, the unit's local code and its state.
"""
import re
from collections import Counter

import openpyxl

COMMON = ["COUNTRY", "POPULATION", "AREA", "LAND"]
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


def base_name(name):
    """A name without a part in brackets: 'Bitola (Битола)' → 'Bitola'."""
    return str(name).split(" (")[0].strip()


def read(path, sources):
    """Return (states, districts, divided, errors). Totals are added up here, not taken from Excel's cache.

    divided: {code: row} for what is cut into units: NUTS regions marked for splitting (kind "nuts", keyed by
    NUTS code) and countries given by units (kind "country", keyed by ISO code).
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

    districts, divided, country_tab = {}, {}, {}
    for number, source in enumerate(sources):
        sheet, kind = source["sheet"], source.get("kind", "nuts")
        code_column = source.get("code_column", DEFAULT_CODE[kind])
        name_column = source.get("name_column", "DISTRICT")
        parent_column = source.get("parent_column", "NUTS3")
        level_column = source.get("level_column")
        columns = COMMON + [name_column, code_column] + ([parent_column] if kind == "split" else []) \
            + ([level_column] if level_column else [])
        for n, r in _rows(book, sheet, columns, errors):
            where = f"{sheet} row {n}"
            if r[code_column] is None or (kind == "split" and r[parent_column] is None):
                errors.append(f"{where}: the code is empty.")
                continue
            name = r[name_column] or code_text(r[code_column])
            whole = source.get("whole", ["entire country"])
            whole = [whole] if isinstance(whole, str) else whole
            level = str(r[level_column]).strip() if level_column else ""
            conf = source.get("countries", {}).get(code_text(r[code_column]), {}) if kind == "country" else {}
            row_kind, unit = kind, kind == "split" or bool(level_column and level.lower() not in whole)
            if kind == "split":
                parent = code_text(r[parent_column])
                local = code_text(r[code_column], source.get("countries", {}).get(parent[:2], {}).get("digits", 0))
                code = f"{parent}-{local}"
            elif conf.get("nuts"):  # units that are NUTS regions known by name (Serbia's districts), or parts of one
                within = re.match(conf.get("within", "(?i)^municipality of (.+)$"), level)
                key = within.group(1).strip() if within else base_name(name)
                if key not in conf["nuts"]:
                    errors.append(f"{where}: {key} has no NUTS code under {code_text(r[code_column])} in settings.json.")
                    continue
                if within:
                    parent, local = conf["nuts"][key], base_name(name)
                    code = f"{parent}-{local}"
                else:
                    parent, local, code, row_kind, unit = None, None, conf["nuts"][key], "nuts", False
            elif unit:  # a unit of a country outside NUTS: known by its name only
                parent, local = code_text(r[code_column]), base_name(name)
                code = f"{parent}-{local}"
                divided.setdefault(parent, {"name": r["COUNTRY"], "country": r["COUNTRY"], "population": None,
                                            "area": None, "where": where, "units": [], "kind": "country"})
            else:
                parent, local, code = None, None, code_text(r[code_column])
                if name.lower() in whole:
                    name = r["COUNTRY"] or code
            if code in districts or (code in divided and not unit):
                first = districts[code]["where"] if code in districts else divided[code]["where"]
                errors.append(f"{where}: code {code} already appears in {first}.")
                continue
            for column in ("POPULATION", "AREA"):  # an area of 0 is allowed: the Vatican rounds to 0 km²
                if not isinstance(r[column], (int, float)) or r[column] < 0 or (column == "POPULATION" and not r[column]):
                    errors.append(f"{where}: {column} of {code} is '{r[column]}', not a positive number.")
                    r[column] = 0
            if row_kind == "nuts" and str(r["LAND"]).lower() == _marker(sources).lower():
                divided[code] = {"name": name, "country": r["COUNTRY"], "population": r["POPULATION"],
                                 "area": r["AREA"], "where": where, "units": [], "kind": "nuts"}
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
                               "kind": "split" if unit else row_kind, "parent": parent, "local": local, "where": where}

    for code, d in districts.items():  # every unit belongs to a divided NUTS region or country
        if d["kind"] != "split":
            continue
        if d["parent"] in divided:
            divided[d["parent"]]["units"].append(code)
        else:
            errors.append(f"{d['where']}: {d['parent']} is not marked '{_marker(sources)}' in the NUTS tab, "
                          f"so {d['name']} cannot be cut out of it.")
    for code, p in divided.items():
        if not p["units"]:
            errors.append(f"{p['where']}: {code} ({p['name']}) is marked '{_marker(sources)}', "
                          "but no row of the sub-NUTS tab (or of its country in non-NUTS data) divides it.")
        if p["kind"] == "country" and code in districts:
            errors.append(f"{p['where']}: {p['name']} is given both whole and by units.")
    for key, state in states.items():
        if not state["districts"]:
            errors.append(f"State {key} ({state['name']}) has no districts.")
    for name, count in Counter(s["name"] for s in states.values()).items():
        if count > 1:
            errors.append(f"The state name {name} is used {count} times.")
    return states, districts, divided, errors


def _marker(sources):
    return next((s["split_marker"] for s in sources if s.get("split_marker")), "parsed")
