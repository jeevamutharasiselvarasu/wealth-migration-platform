"""Generate the demo migration dataset: messy legacy files, a vendor return file, reference workbooks, and the answer key.

Run:  python demo_data/generate.py          (writes next to this file; the output is deterministic)

The generator first builds a clean "truth" (what the target system should hold), then serializes it into the awkward
shapes a real acquired firm sends: several files per entity, different column names and date formats, code spellings,
two advisor systems, a vendor file that supplies the rep ID, and a few deliberate bad rows. The expected/ folder is the
answer key: what a correct migration produces, plus the rows that must be reported as exceptions and why.
"""
import csv
import json
import random
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from datetime import datetime
from openpyxl import Workbook

HERE = Path(__file__).resolve().parent
SOURCE, REFERENCE, VENDOR, EXPECTED = (HERE / n for n in ("source", "reference", "vendor", "expected"))
rnd = random.Random(20260101)

SURNAMES = ["Hartwell", "Okafor", "Lindqvist", "Marchetti", "Nakamura", "Abernathy", "Delacroix", "Whitfield", "Castellano", "Ramanathan",
            "Fairbanks", "Oyelaran", "Kowalski", "Brightwater", "Alvarez", "Thornbury", "Sandoval", "Eriksen", "Pemberton", "Guerrero",
            "Ashworth", "Yamamoto", "Dunleavy", "Villanueva", "Stoneham", "Bergstrom", "Achebe", "Montclair", "Rosenthal", "Quinlan",
            "Haldane", "Mukherjee", "Ostrander", "Fontaine", "Kingsley", "Tambe", "Larkspur", "Whitcombe", "Navarro", "Prescott"]
FIRST_M = ["Louis", "James", "Daniel", "Marcus", "Henry", "Omar", "Peter", "Victor", "Samuel", "Andre", "Raj", "Tomas", "Ethan", "Felix"]
FIRST_F = ["Grace", "Amelia", "Priya", "Sofia", "Hannah", "Naomi", "Clara", "Elena", "Mei", "Isabel", "Tara", "Lucia", "Nora", "Ingrid"]
KIDS = ["Oliver", "Maya", "Leo", "Zoe", "Caleb", "Ava", "Noah", "Ruby"]
STATES = ["MA", "NY", "CT", "NJ", "PA", "CA", "TX", "FL", "IL", "WA"]
OFFICES = {"Boston": "B100", "New York": "B200", "Hartford": "B300", "Chicago": "B400", "Seattle": "B500"}
CUSTODIANS = {"C01": "Schwab", "C02": "Fidelity", "C03": "Pershing", "C04": "Altruist"}
TYPE_SPELLINGS = {
    "Individual": ["IND", "INDIV", "Individual"],
    "Joint": ["JTWROS", "JOINT", "Joint Tenants"],
    "IRA Rollover": ["ROLLOVER IRA", "IRA-R", "Rollover IRA"],
    "Roth IRA": ["ROTH", "ROTH IRA"],
    "Trust": ["TRUST", "TR"],
}
SYMBOLS = {"VTI": 245.0, "VXUS": 62.0, "BND": 73.0, "AAPL": 190.0, "MSFT": 410.0, "AGG": 98.0, "QQQ": 440.0, "VNQ": 88.0, "SCHD": 79.0, "IEFA": 72.0}
MODELS = [
    ("MDL-CONS", "Capital Preservation", "Income", 1, {"BND": 50, "AGG": 30, "SCHD": 20}),
    ("MDL-INCM", "Income Plus", "Income", 2, {"BND": 35, "SCHD": 30, "VTI": 20, "VNQ": 15}),
    ("MDL-BAL", "Balanced Growth", "Balanced", 3, {"VTI": 35, "VXUS": 20, "BND": 30, "VNQ": 15}),
    ("MDL-GROW", "Long Term Growth", "Growth", 4, {"VTI": 40, "VXUS": 25, "QQQ": 20, "BND": 15}),
    ("MDL-AGGR", "Aggressive Growth", "Growth", 5, {"QQQ": 35, "VTI": 30, "AAPL": 15, "MSFT": 20}),
    ("MDL-THEM", "Thematic Technology", "Thematic", 5, {"AAPL": 30, "MSFT": 30, "QQQ": 40}),
]
RISK = {1: "Conservative", 2: "Moderately Conservative", 3: "Moderate", 4: "Growth", 5: "Aggressive"}
BAD_WEIGHT_MODEL = "MDL-THEM"  # its legacy weights sum to 99, so the demo shows a validation exception



def freeze_zip(path):
    """An xlsx is a zip that stamps each member with the current time; rewrite it with a fixed time so reruns give identical bytes."""
    import zipfile
    with zipfile.ZipFile(path) as z:
        members = [(i.filename, z.read(i.filename)) for i in z.infolist()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members:
            if name == "docProps/core.xml":  # openpyxl stamps "modified" with the save time
                import re
                data = re.sub(rb"(<dcterms:modified[^>]*>)[^<]*", rb"\g<1>2026-01-01T00:00:00Z", data)
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)


def d2(x):
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def rand_date(a, b):
    return a + timedelta(days=rnd.randint(0, (b - a).days))


def write_csv(path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def phone_variants(digits):
    a, b, c = digits[:3], digits[3:6], digits[6:]
    return rnd.choice([f"({a}) {b}-{c}", f"{a}.{b}.{c}", digits, f"{a}-{b}-{c}"])


def money_text(v):
    v = d2(v)
    s = f"{abs(v):,.2f}"
    return f"({s})" if v < 0 else f"${s}"


# ----------------------------------------------------------------------------------------------------------- truth
def build_truth():
    t = {"exceptions": []}
    # advisors -----------------------------------------------------------------------------------------------
    advisors = []
    names = rnd.sample(FIRST_M + FIRST_F, 12)
    surnames = rnd.sample(SURNAMES, 12)
    office_names = list(OFFICES)
    for i in range(12):
        office = office_names[i % 5]
        in_a, in_b = (True, True) if i < 8 else ((True, False) if i < 10 else (False, True))
        adv = {"first": names[i], "last": surnames[i], "office": office, "branch": OFFICES[office], "hire": rand_date(date(2008, 1, 1), date(2022, 6, 30)),
               "term": rand_date(date(2024, 3, 1), date(2025, 9, 30)) if i in (3, 11) else None, "in_a": in_a, "in_b": in_b,
               "a_id": f"ADV{100 + i}" if in_a else None, "emp_no": f"E{7000 + i}" if in_b else None}
        adv["email"] = f"{adv['first']}.{adv['last']}@advisory-demo.test".lower()
        adv["advisor_id"] = adv["a_id"] or f"B-{adv['emp_no']}"
        adv["status"] = "Terminated" if adv["term"] else "Active"
        advisors.append(adv)
    t["advisors"] = advisors
    active_adv = [a for a in advisors if not a["term"]]

    # households and clients ---------------------------------------------------------------------------------
    households, clients, members = [], [], []
    seq = 1000
    for h in range(40):
        surname = SURNAMES[h]
        hid = f"HH{2000 + h}"
        size = rnd.choice([1, 2, 2, 3])
        people = []
        for k in range(size):
            seq += 1
            female = rnd.random() < 0.5
            first = rnd.choice(FIRST_F if female else FIRST_M) if k < 2 else rnd.choice(KIDS)
            dob = rand_date(date(1948, 1, 1), date(1985, 12, 31)) if k < 2 else rand_date(date(1998, 1, 1), date(2008, 12, 31))
            digits = f"{rnd.choice(['617', '212', '860', '312', '206', '415'])}{rnd.randint(2000000, 9999999)}"
            people.append({"client_no": f"CL-{seq}", "type": "Individual", "first": first, "last": surname, "legal": f"{first} {surname}",
                           "dob": dob, "email": f"{first}.{surname}{seq}@example.test".lower(), "phone": digits, "state": rnd.choice(STATES),
                           "household": hid, "role": ["HOH", "SPS", "CHD"][k], "primary": k == 0})
        if rnd.random() < 0.2:  # a trust or business owned by the household
            seq += 1
            kind = rnd.choice(["TR", "LLC"])
            legal = f"{surname} Family Trust" if kind == "TR" else f"{surname} Holdings LLC"
            people.append({"client_no": f"CL-{seq}", "type": "Trust" if kind == "TR" else "Business", "entity_kind": kind, "first": "", "last": "",
                           "legal": legal, "dob": None, "email": f"office@{surname.lower()}{seq}.test", "phone": f"617{rnd.randint(2000000, 9999999)}",
                           "state": people[0]["state"], "household": hid, "role": "ENT", "primary": False})
        for p in people:
            clients.append(p)
            members.append(p)
        opened = rand_date(date(2006, 1, 1), date(2023, 12, 31))
        status = rnd.choices(["A", "I", "C"], [88, 6, 6])[0]
        households.append({"id": hid, "surname": surname, "people": people, "opened": opened, "status_code": status,
                           "status": "Active" if status == "A" else "Inactive", "branch": rnd.choice(active_adv)["branch"]})
    t["households"], t["clients"] = households, clients

    # models -------------------------------------------------------------------------------------------------
    t["models"] = [{"id": m[0], "name": m[1], "strategy": m[2], "risk": m[3], "holdings": m[4]} for m in MODELS]

    # accounts -----------------------------------------------------------------------------------------------
    accounts, owners = [], []
    anum = 100200
    adv_by_ref = {}
    for a in advisors:
        for ref in (a["a_id"], a["emp_no"]):
            if ref:
                adv_by_ref[ref] = a
    rep_for = {}
    for h in households:
        for p in h["people"]:
            for _ in range(rnd.choice([1, 1, 2, 3]) if p["type"] == "Individual" else 1):
                anum += rnd.randint(1, 9)
                kind = "Trust" if p["type"] == "Trust" else rnd.choices(["Individual", "Joint", "IRA Rollover", "Roth IRA"], [40, 25, 20, 15])[0]
                if p["type"] == "Business":
                    kind = "Individual"
                adv = rnd.choice(active_adv + [a for a in advisors if a["term"]][:1])
                ref = adv["a_id"] if adv["in_a"] and not (adv["in_b"] and rnd.random() < 0.15) else adv["emp_no"]
                opened = rand_date(max(date(2007, 1, 1), h["opened"]), date(2024, 11, 30))
                closed = rand_date(opened + timedelta(days=200), date(2025, 10, 31)) if rnd.random() < 0.12 and opened < date(2025, 3, 1) else None
                model = rnd.choice(MODELS)[0] if rnd.random() > 0.15 else None
                acct = {"acct_no": f"AC-{anum}", "client": p, "household": h["id"], "kind": kind, "advisor": adv, "advisor_ref": ref,
                        "opened": opened, "closed": closed, "custodian_code": rnd.choice(list(CUSTODIANS)), "model": model}
                accounts.append(acct)
                if kind == "Joint":
                    spouse = [q for q in h["people"] if q is not p and q["type"] == "Individual"]
                    if spouse:
                        owners.append({"acct": acct["acct_no"], "client": spouse[0]["client_no"], "role": "Joint Owner"})
                owners.append({"acct": acct["acct_no"], "client": p["client_no"], "role": "Primary Owner"})
    t["accounts"], t["owners"] = accounts, owners

    # deliberate problems ------------------------------------------------------------------------------------
    t["bad_type"] = {accounts[7]["acct_no"], accounts[41]["acct_no"]}
    t["orphans"] = {accounts[19]["acct_no"]: "CL-9999", accounts[63]["acct_no"]: "CL-9998"}
    t["no_vendor"] = {accounts[28]["acct_no"], accounts[55]["acct_no"], accounts[77]["acct_no"]}
    # vendor rep ids: the vendor assigns one per (account, branch)
    for a in accounts:
        rep_for[a["acct_no"]] = f"REP-{a['advisor']['branch']}-{rnd.randint(1000, 9999)}"
    t["rep"] = rep_for

    # transactions -------------------------------------------------------------------------------------------
    txns = []
    n = {2024: 0, 2025: 0}
    for a in accounts:
        for _ in range(rnd.randint(4, 8)):
            lo = max(a["opened"], date(2024, 1, 2))
            hi = min(a["closed"] or date(2025, 12, 12), date(2025, 12, 12))
            if lo >= hi:
                continue
            day = rand_date(lo, hi)
            kind = rnd.choices(["Buy", "Sell", "Dividend", "Fee"], [45, 20, 25, 10])[0]
            sym = rnd.choice(list(SYMBOLS))
            price = d2(SYMBOLS[sym] * rnd.uniform(0.9, 1.1))
            qty = d2(rnd.randint(5, 120))
            if kind in ("Buy", "Sell"):
                amount = d2(qty * price) * (-1 if kind == "Buy" else 1)
            elif kind == "Dividend":
                qty, amount = None, d2(rnd.uniform(15, 900))
            else:
                qty, price, sym, amount = None, None, "", d2(-rnd.uniform(5, 60))
            n[day.year] += 1
            txns.append({"id": f"T{str(day.year)[2:]}-{n[day.year]:06d}", "acct": a["acct_no"], "date": day, "kind": kind, "symbol": sym,
                         "qty": qty, "price": price, "amount": amount})
    t["txns"] = txns
    return t


# ------------------------------------------------------------------------------------------------------- serializers
def write_legacy(t):
    # households + members (two files, joined on HH_ID)
    write_csv(SOURCE / "hh_master.csv", ["HH_ID", "HH_NAME", "OPEN_DT", "STATUS_CD", "BRANCH_CD"],
              [[h["id"], f"{h['surname']}, " + " & ".join(p["first"] for p in h["people"] if p["type"] == "Individual" and p["role"] != "CHD"),
                h["opened"].strftime("%m/%d/%Y"), h["status_code"], h["branch"]] for h in t["households"]])
    write_csv(SOURCE / "hh_members.csv", ["HH_ID", "CLIENT_NO", "ROLE_CD", "PRIMARY_FLG"],
              [[p["household"], p["client_no"], p["role"], "Y" if p["primary"] else "N"] for p in t["clients"]])
    # clients: individuals and entities arrive in separate files
    ind = [p for p in t["clients"] if p["type"] == "Individual"]
    ent = [p for p in t["clients"] if p["type"] != "Individual"]
    write_csv(SOURCE / "clients_individuals.csv", ["CLIENT_NO", "FNAME", "LNAME", "DOB", "EMAIL", "PHONE", "ST"],
              [[p["client_no"], p["first"], p["last"], p["dob"].strftime("%Y%m%d"),
                p["email"].upper() if rnd.random() < 0.15 else p["email"], phone_variants(p["phone"]), p["state"]] for p in ind])
    write_csv(SOURCE / "clients_entities.csv", ["CLIENT_NO", "ENTITY_NAME", "ENTITY_KIND", "EMAIL", "PHONE", "ST"],
              [[p["client_no"], p["legal"], p["entity_kind"], p["email"], phone_variants(p["phone"]), p["state"]] for p in ent])
    # advisors: two systems
    write_csv(SOURCE / "advisors_system_a.csv", ["ADV_ID", "ADV_NAME", "BRANCH_CD", "HIRE_DT", "ADV_STATUS"],
              [[a["a_id"], f"{a['last']}, {a['first']}", a["branch"], a["hire"].strftime("%m/%d/%Y"), "TRM" if a["term"] else "ACT"]
               for a in t["advisors"] if a["in_a"]])
    write_csv(SOURCE / "advisors_system_b.csv", ["EMP_NO", "FIRST_NM", "LAST_NM", "EMAIL_ADDR", "OFFICE_NM", "TERM_DT"],
              [[a["emp_no"], a["first"], a["last"], a["email"].title().replace("@Advisory-Demo.Test", "@advisory-demo.test") if rnd.random() < 0.3 else a["email"],
                a["office"], a["term"].strftime("%Y-%m-%d") if a["term"] else ""] for a in t["advisors"] if a["in_b"]])
    # accounts and owners
    rows = []
    for a in t["accounts"]:
        raw_type = "XYZ" if a["acct_no"] in t["bad_type"] else rnd.choice(TYPE_SPELLINGS[a["kind"]])
        client_no = t["orphans"].get(a["acct_no"], a["client"]["client_no"])
        rows.append([a["acct_no"], client_no, a["household"], raw_type, a["custodian_code"], a["opened"].strftime("%d-%b-%Y"),
                     a["closed"].strftime("%d-%b-%Y") if a["closed"] else "", a["advisor_ref"], a["model"] or ""])
    write_csv(SOURCE / "accounts.csv", ["ACCT_NO", "CLIENT_NO", "HH_ID", "ACCT_TYPE_CD", "CUST_CD", "OPEN_DT", "CLOSE_DT", "ADV_REF", "MODEL_CD"], rows)
    write_csv(SOURCE / "account_owners.csv", ["ACCT_NO", "CLIENT_NO", "OWNER_ROLE"], [[o["acct"], o["client"], o["role"]] for o in t["owners"]])
    # models: header and weights
    write_csv(SOURCE / "models.csv", ["MODEL_CD", "MODEL_DESC", "STRAT_TYPE", "RISK_LVL"], [[m["id"], m["name"], m["strategy"], m["risk"]] for m in t["models"]])
    wrows = []
    for m in t["models"]:
        for sym, pct in m["holdings"].items():
            wrows.append([m["id"], sym, pct - 1 if (m["id"] == BAD_WEIGHT_MODEL and sym == "QQQ") else pct])
    write_csv(SOURCE / "model_weights.csv", ["MODEL_CD", "TICKER", "ALLOC_PCT"], wrows)
    # transactions: 2024 as csv, 2025 as an Excel workbook with different headers
    code = {"Buy": "BUY", "Sell": "SEL", "Dividend": "DIV", "Fee": "FEE"}
    t24 = [x for x in t["txns"] if x["date"].year == 2024]
    t25 = [x for x in t["txns"] if x["date"].year == 2025]
    write_csv(SOURCE / "transactions_2024.csv", ["TXN_ID", "ACCT_NO", "TRADE_DT", "TXN_TYPE_CD", "SYMBOL", "QTY", "PRICE", "AMT"],
              [[x["id"], x["acct"], x["date"].isoformat(), code[x["kind"]], x["symbol"], x["qty"] if x["qty"] is not None else "",
                x["price"] if x["price"] is not None else "", money_text(x["amount"])] for x in t24])
    wb = Workbook()
    ws = wb.active
    ws.title = "Trades 2025"
    ws.append(["Ref", "Account", "Trade Date", "Type", "Ticker", "Shares", "Unit Price", "Net Amount"])
    for x in t25:
        ws.append([x["id"], x["acct"], datetime.combine(x["date"], datetime.min.time()), x["kind"], x["symbol"] or None,
                   float(x["qty"]) if x["qty"] is not None else None, float(x["price"]) if x["price"] is not None else None, float(x["amount"])])
    SOURCE.mkdir(parents=True, exist_ok=True)
    wb.properties.created = wb.properties.modified = datetime(2026, 1, 1)  # fixed, so regenerating gives identical bytes
    wb.save(SOURCE / "transactions_2025.xlsx")
    freeze_zip(SOURCE / "transactions_2025.xlsx")


def write_reference(t):
    REFERENCE.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Custodians"
    ws.append(["CODE", "CUSTODIAN_NAME"])
    for k, v in CUSTODIANS.items():
        ws.append([k, v])
    ws2 = wb.create_sheet("Offices")
    ws2.append(["OFFICE_NM", "BRANCH_CD"])
    for k, v in OFFICES.items():
        ws2.append([k, v])
    wb.properties.created = wb.properties.modified = datetime(2026, 1, 1)
    wb.save(REFERENCE / "crosswalks.xlsx")
    freeze_zip(REFERENCE / "crosswalks.xlsx")


def write_vendor(t):
    VENDOR.mkdir(parents=True, exist_ok=True)
    # what the platform sends out: the account number from the accounts file and the branch code of that account's advisor
    write_csv(VENDOR / "vendor_request_expected.csv", ["ACCT_NO", "BRANCH_CD"], [[a["acct_no"], a["advisor"]["branch"]] for a in t["accounts"]])
    # what the vendor sends back; X_REF_CD is the column the business rule names as the rep ID
    rows = []
    for i, a in enumerate(t["accounts"]):
        if a["acct_no"] in t["no_vendor"]:
            continue
        rows.append([a["acct_no"], a["advisor"]["branch"], f"VND-{880000 + i}", t["rep"][a["acct_no"]], rnd.choice(["0.99", "0.97", "1.00"])])
    write_csv(VENDOR / "vendor_return.csv", ["LOOKUP_ACCT", "LOOKUP_BRANCH", "VENDOR_REF", "X_REF_CD", "MATCH_SCORE"], rows)


def write_expected(t):
    EXPECTED.mkdir(parents=True, exist_ok=True)
    exc = []
    bad_accounts = set(t["bad_type"]) | set(t["orphans"])
    # households
    write_csv(EXPECTED / "TARGET_HOUSEHOLD.csv", ["HOUSEHOLD_ID", "HOUSEHOLD_NAME", "PRIMARY_CLIENT_ID", "STATUS", "OPENED_ON", "BRANCH_CODE"],
              [[h["id"], f"{h['surname']} Family", next(p["client_no"] for p in h["people"] if p["primary"]), h["status"], h["opened"].isoformat(), h["branch"]]
               for h in t["households"]])
    write_csv(EXPECTED / "TARGET_CLIENT.csv", ["CLIENT_ID", "CLIENT_TYPE", "FIRST_NAME", "LAST_NAME", "LEGAL_NAME", "DATE_OF_BIRTH", "EMAIL", "PHONE", "STATE", "HOUSEHOLD_ID"],
              [[p["client_no"], p["type"], p["first"], p["last"], p["legal"], p["dob"].isoformat() if p["dob"] else "", p["email"],
                f"{p['phone'][:3]}-{p['phone'][3:6]}-{p['phone'][6:]}", p["state"], p["household"]] for p in t["clients"]])
    write_csv(EXPECTED / "TARGET_ADVISOR.csv", ["ADVISOR_ID", "FULL_NAME", "EMAIL", "BRANCH_CODE", "HIRE_DATE", "STATUS", "TERMINATED_ON"],
              [[a["advisor_id"], f"{a['first']} {a['last']}", a["email"] if a["in_b"] else "", a["branch"], a["hire"].isoformat() if a["in_a"] else "", a["status"],
                a["term"].isoformat() if a["term"] else ""] for a in t["advisors"]])
    write_csv(EXPECTED / "TARGET_MODEL.csv", ["MODEL_ID", "MODEL_NAME", "STRATEGY", "RISK_LEVEL"], [[m["id"], m["name"], m["strategy"], RISK[m["risk"]]] for m in t["models"]])
    wrows = []
    for m in t["models"]:
        if m["id"] == BAD_WEIGHT_MODEL:
            exc.append(["MODEL_HOLDING", m["id"], "Model weights sum to 99, not 100; holdings are held back for review"])
            continue
        wrows += [[m["id"], s, p] for s, p in m["holdings"].items()]
    write_csv(EXPECTED / "TARGET_MODEL_HOLDING.csv", ["MODEL_ID", "SYMBOL", "WEIGHT_PERCENT"], wrows)
    arows, orows, okaccts = [], [], set()
    for a in t["accounts"]:
        if a["acct_no"] in t["bad_type"]:
            exc.append(["ACCOUNT", a["acct_no"], "Account type code XYZ is not in the approved list"])
            continue
        if a["acct_no"] in t["orphans"]:
            exc.append(["ACCOUNT", a["acct_no"], f"Client {t['orphans'][a['acct_no']]} does not exist in either client file"])
            continue
        okaccts.add(a["acct_no"])
        rep = "" if a["acct_no"] in t["no_vendor"] else t["rep"][a["acct_no"]]
        if not rep:
            exc.append(["ACCOUNT_REP_ID", a["acct_no"], "Vendor returned no rep ID for this account and branch; migrated with a blank rep ID"])
        arows.append([a["acct_no"], a["client"]["client_no"], a["household"], a["advisor"]["advisor_id"], rep, a["model"] or "UNMANAGED", a["kind"],
                      CUSTODIANS[a["custodian_code"]], "Closed" if a["closed"] else "Open", a["opened"].isoformat(), a["closed"].isoformat() if a["closed"] else ""])
    write_csv(EXPECTED / "TARGET_ACCOUNT.csv", ["ACCOUNT_ID", "CLIENT_ID", "HOUSEHOLD_ID", "ADVISOR_ID", "REP_ID", "MODEL_ID", "ACCOUNT_TYPE", "CUSTODIAN", "STATUS", "OPENED_ON", "CLOSED_ON"], arows)
    write_csv(EXPECTED / "TARGET_ACCOUNT_OWNER.csv", ["ACCOUNT_ID", "CLIENT_ID", "OWNER_ROLE"], [[o["acct"], o["client"], o["role"]] for o in t["owners"] if o["acct"] in okaccts])
    trows, dropped = [], 0
    for x in t["txns"]:
        if x["acct"] not in okaccts:
            dropped += 1
            continue
        trows.append([x["id"], x["acct"], x["date"].isoformat(), x["kind"], x["symbol"], x["qty"] if x["qty"] is not None else "", x["price"] if x["price"] is not None else "", x["amount"]])
    write_csv(EXPECTED / "TARGET_TRANSACTION.csv", ["TRANSACTION_ID", "ACCOUNT_ID", "TRADE_DATE", "TRANSACTION_TYPE", "SYMBOL", "QUANTITY", "PRICE", "AMOUNT"], trows)
    exc.append(["TRANSACTION", f"{dropped} rows", "Transactions on accounts that were not migrated are held back with their account"])
    write_csv(EXPECTED / "exceptions.csv", ["ENTITY", "KEY", "REASON"], exc)
    summary = {name: sum(1 for _ in open(EXPECTED / f"{name}.csv", encoding="utf-8")) - 1
               for name in ("TARGET_HOUSEHOLD", "TARGET_CLIENT", "TARGET_ADVISOR", "TARGET_ACCOUNT", "TARGET_ACCOUNT_OWNER", "TARGET_MODEL", "TARGET_MODEL_HOLDING", "TARGET_TRANSACTION")}
    summary["exceptions"] = len(exc)
    (EXPECTED / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


def write_target_schema():
    def col(name, typ="string", required=False):
        return {"name": name, "type": typ, "required": required}
    tables = [
        ("TARGET_HOUSEHOLD", [col("HOUSEHOLD_ID", required=True), col("HOUSEHOLD_NAME"), col("PRIMARY_CLIENT_ID"), col("STATUS"), col("OPENED_ON", "date"), col("BRANCH_CODE")]),
        ("TARGET_CLIENT", [col("CLIENT_ID", required=True), col("CLIENT_TYPE"), col("FIRST_NAME"), col("LAST_NAME"), col("LEGAL_NAME"), col("DATE_OF_BIRTH", "date"), col("EMAIL"), col("PHONE"), col("STATE"), col("HOUSEHOLD_ID")]),
        ("TARGET_ADVISOR", [col("ADVISOR_ID", required=True), col("FULL_NAME"), col("EMAIL"), col("BRANCH_CODE"), col("HIRE_DATE", "date"), col("STATUS"), col("TERMINATED_ON", "date")]),
        ("TARGET_MODEL", [col("MODEL_ID", required=True), col("MODEL_NAME"), col("STRATEGY"), col("RISK_LEVEL")]),
        ("TARGET_MODEL_HOLDING", [col("MODEL_ID", required=True), col("SYMBOL", required=True), col("WEIGHT_PERCENT", "decimal")]),
        ("TARGET_ACCOUNT", [col("ACCOUNT_ID", required=True), col("CLIENT_ID"), col("HOUSEHOLD_ID"), col("ADVISOR_ID"), col("REP_ID"), col("MODEL_ID"), col("ACCOUNT_TYPE"), col("CUSTODIAN"), col("STATUS"), col("OPENED_ON", "date"), col("CLOSED_ON", "date")]),
        ("TARGET_ACCOUNT_OWNER", [col("ACCOUNT_ID", required=True), col("CLIENT_ID", required=True), col("OWNER_ROLE")]),
        ("TARGET_TRANSACTION", [col("TRANSACTION_ID", required=True), col("ACCOUNT_ID"), col("TRADE_DATE", "date"), col("TRANSACTION_TYPE"), col("SYMBOL"), col("QUANTITY", "decimal"), col("PRICE", "decimal"), col("AMOUNT", "decimal")]),
    ]
    (HERE / "target_schema.json").write_text(json.dumps({"system": "Demo target", "tables": [{"name": n, "columns": c} for n, c in tables]}, indent=1), encoding="utf-8")


def main():
    rnd.seed(20260101)  # the output is identical on every run
    t = build_truth()
    write_legacy(t)
    write_reference(t)
    write_vendor(t)
    write_expected(t)
    write_target_schema()
    print(json.loads((EXPECTED / "summary.json").read_text()))


if __name__ == "__main__":
    main()
