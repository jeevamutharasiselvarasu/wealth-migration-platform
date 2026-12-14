"""Write expected/golden_rules.json: the rules a careful person would extract from reference/migration_notes.txt.

Used two ways: as the reference when scoring a model's proposals, and as the canned reply of a fake model in tests.
Each rule lists the exact words it relies on (quotes); the segment ids are looked up from the notes, so the file stays valid if the notes are re-flowed.
Run:  python demo_data/build_golden.py
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from control_plane.services import rule_proposals as rp  # noqa: E402

HH, CL, AD, AC, MD, TX = ("TARGET_HOUSEHOLD", "TARGET_CLIENT", "TARGET_ADVISOR", "TARGET_ACCOUNT", "TARGET_MODEL", "TARGET_TRANSACTION")


def S(f, c):
    return {"file": f, "column": c}


def step(kind, **params):
    return {"kind": kind, "params": params}


ACCOUNT_TYPES = {"IND": "Individual", "INDIV": "Individual", "Individual": "Individual", "JTWROS": "Joint", "JOINT": "Joint", "Joint Tenants": "Joint",
                 "ROLLOVER IRA": "IRA Rollover", "IRA-R": "IRA Rollover", "Rollover IRA": "IRA Rollover", "ROTH": "Roth IRA", "ROTH IRA": "Roth IRA",
                 "TRUST": "Trust", "TR": "Trust"}
RISK = {"1": "Conservative", "2": "Moderately Conservative", "3": "Moderate", "4": "Growth", "5": "Aggressive"}

# (table, field, sources, steps, explanation, confidence, quotes, assumptions)
RULES = [
    (HH, "HOUSEHOLD_NAME", [S("hh_master.csv", "HH_NAME")], [step("SPLIT_PART", delimiter=",", index=0), step("TEMPLATE", template="{0} Family")],
     "Family name before the comma, followed by the word Family.", 0.95, ["take whatever comes before the comma and add the word Family"], []),
    (HH, "STATUS", [S("hh_master.csv", "STATUS_CD")], [step("VALUE_MAP", map={"A": "Active"}, default="Inactive")],
     "A is Active; every other code is Inactive.", 0.93, ["A means active", "Anything else (I or C) we treat as inactive"], []),
    (HH, "OPENED_ON", [S("hh_master.csv", "OPEN_DT")], [step("DATE_CONVERT", input_formats=["MM/DD/YYYY"])],
     "Month/day/year dates become year-month-day.", 0.95, ["Their open date is month/day/year"], []),
    (HH, "BRANCH_CODE", [S("hh_master.csv", "BRANCH_CD")], [step("COPY")], "Branch carries across.", 0.9, ["The branch just carries across"], []),
    (HH, "PRIMARY_CLIENT_ID", [S("hh_members.csv", "CLIENT_NO")],
     [step("PICK_FLAGGED", file="hh_members.csv", group_column="HH_ID", flag_column="PRIMARY_FLG", flag_value="Y", return_column="CLIENT_NO")],
     "The member flagged Y is the household's primary client.", 0.9, ["The person flagged Y in the primary column is the primary client for that household"], []),

    (CL, "*", [S("clients_individuals.csv", "CLIENT_NO"), S("clients_entities.csv", "CLIENT_NO")],
     [step("UNION_FILES", files=["clients_individuals.csv", "clients_entities.csv"])], "People and entities together form the client list.", 0.95,
     ["Clients come in two files: one for people and one for trusts and companies"], []),
    (CL, "LEGAL_NAME", [S("clients_individuals.csv", "FNAME"), S("clients_individuals.csv", "LNAME")], [step("CONCAT", separator=" ")],
     "First and last name with a space.", 0.95, ["the legal name is first name and last name with a space between"], []),
    (CL, "LEGAL_NAME", [S("clients_entities.csv", "ENTITY_NAME")], [step("COPY")], "Entities use the entity name.", 0.9,
     ["For the entity file the name is just the entity name"], []),
    (CL, "DATE_OF_BIRTH", [S("clients_individuals.csv", "DOB")], [step("DATE_CONVERT", input_formats=["YYYYMMDD"])],
     "Eight digits, year first, become a date.", 0.95, ["Their date of birth is eight digits with no separators (year, month, day) - convert it to the normal date"], []),
    (CL, "CLIENT_TYPE", [S("clients_entities.csv", "ENTITY_KIND")], [step("VALUE_MAP", map={"TR": "Trust", "LLC": "Business"}, strict=True)],
     "TR is a Trust and LLC is a Business.", 0.92, ["TR means a Trust, LLC means a Business"], []),
    (CL, "CLIENT_TYPE", [S("clients_individuals.csv", "CLIENT_NO")], [step("CONSTANT", value="Individual")], "People are Individuals.", 0.9,
     ["People are Individuals"], []),
    (CL, "PHONE", [S("clients_individuals.csv", "PHONE"), S("clients_entities.csv", "PHONE")], [step("FORMAT_DIGITS", pattern="XXX-XXX-XXXX")],
     "Ten digits laid out with dashes.", 0.93, ["We want 617-555-0142 style, ten digits with dashes"], []),
    (CL, "EMAIL", [S("clients_individuals.csv", "EMAIL"), S("clients_entities.csv", "EMAIL")], [step("CASE", mode="lower")], "Emails in lower case.", 0.95,
     ["Emails should all be lower case"], []),
    (CL, "HOUSEHOLD_ID", [S("hh_members.csv", "CLIENT_NO")], [step("JOIN_LOOKUP", file="hh_members.csv", left_key="CLIENT_NO", right_key="CLIENT_NO", return_column="HH_ID")],
     "The household comes from the members file.", 0.9, ["Each client's household comes from the members file"], []),

    (AD, "*", [S("advisors_system_a.csv", "ADV_NAME"), S("advisors_system_b.csv", "LAST_NM")],
     [step("MATCH_MERGE", files=["advisors_system_a.csv", "advisors_system_b.csv"], match_on=[{"left": S("advisors_system_a.csv", "ADV_NAME"), "right": [S("advisors_system_b.csv", "FIRST_NM"), S("advisors_system_b.csv", "LAST_NM")]}],
           precedence=["advisors_system_a.csv", "advisors_system_b.csv"], note="System A name is 'Last, First'; system B has first and last separately.")],
     "The same advisor in both systems is matched by name and merged.", 0.85, ["Most advisors are in both, so line them up by name"],
     ["Name matching compares 'Last, First' with the two system B name columns."]),
    (AD, "ADVISOR_ID", [S("advisors_system_a.csv", "ADV_ID"), S("advisors_system_b.csv", "EMP_NO")],
     [step("COALESCE_SOURCES", order=[{"file": "advisors_system_a.csv", "column": "ADV_ID"}, {"file": "advisors_system_b.csv", "column": "EMP_NO", "prefix": "B-"}])],
     "System A ID if present, otherwise B- plus the employee number.", 0.95,
     ["The advisor ID we keep is the system A ID when there is one; if the person is only in system B, use B- followed by the employee number"], []),
    (AD, "FULL_NAME", [S("advisors_system_b.csv", "FIRST_NM"), S("advisors_system_b.csv", "LAST_NM")], [step("CONCAT", separator=" ")],
     "First name then last name.", 0.92, ["Full name on our side is first name then last name"], []),
    (AD, "FULL_NAME", [S("advisors_system_a.csv", "ADV_NAME")], [step("SPLIT_ALL", delimiter=","), step("TEMPLATE", template="{1} {0}")],
     "For advisors only in system A, 'Last, First' is turned around.", 0.85, ["Full name on our side is first name then last name", "a name written \"Last, First\""],
     ["System A writes the name as Last, First, so it is reordered."]),
    (AD, "EMAIL", [S("advisors_system_b.csv", "EMAIL_ADDR")], [step("CASE", mode="lower")], "System B email, lower case.", 0.95,
     ["The email comes from system B, in lower case"], []),
    (AD, "HIRE_DATE", [S("advisors_system_a.csv", "HIRE_DT")], [step("DATE_CONVERT", input_formats=["MM/DD/YYYY"])],
     "System A hire date; blank when the advisor is only in system B.", 0.9, ["Hire date only exists in system A, so leave it blank for system B only people"], []),
    (AD, "BRANCH_CODE", [S("advisors_system_a.csv", "BRANCH_CD")], [step("COPY")], "Branch code from system A.", 0.9, ["Branch code comes from system A"], []),
    (AD, "BRANCH_CODE", [S("advisors_system_b.csv", "OFFICE_NM")],
     [step("CROSSWALK", workbook="crosswalks.xlsx", sheet="Offices", key_column="OFFICE_NM", value_column="BRANCH_CD")],
     "For system B only advisors, the office name is looked up in the Offices sheet.", 0.92,
     ["when someone is only in system B, look up their office name in the Offices sheet of the crosswalk workbook"], []),
    (AD, "STATUS", [S("advisors_system_b.csv", "TERM_DT"), S("advisors_system_a.csv", "ADV_STATUS")],
     [step("CONDITIONAL", when=[{"column": "TERM_DT", "op": "NOT_BLANK"}, {"column": "ADV_STATUS", "op": "EQUALS", "value": "TRM"}], then="Terminated", **{"else": "Active"})],
     "Terminated when system B has a termination date (or system A says TRM), otherwise Active.", 0.85,
     ["Someone is Terminated if system B has a termination date (or system A says TRM), otherwise Active"], []),
    (AD, "TERMINATED_ON", [S("advisors_system_b.csv", "TERM_DT")], [step("DATE_CONVERT", input_formats=["YYYY-MM-DD"])], "The termination date is kept.", 0.85,
     ["and we keep the termination date"], []),

    (AC, "CLIENT_ID", [S("accounts.csv", "CLIENT_NO")],
     [step("REQUIRE_REFERENCE", references=[S("clients_individuals.csv", "CLIENT_NO"), S("clients_entities.csv", "CLIENT_NO")], on_fail="REJECT_ROW")],
     "The client must exist in a client file, otherwise the account is not migrated and is reported.", 0.95,
     ["the client has to exist in one of the two client files - if it does not, do not migrate the account, report it"], []),
    (AC, "ACCOUNT_TYPE", [S("accounts.csv", "ACCT_TYPE_CD")], [step("VALUE_MAP", map=ACCOUNT_TYPES, case_insensitive=True, strict=True)],
     "Known spellings map to five account types; anything else is rejected and reported.", 0.95,
     ["Individual, IND and INDIV all mean Individual", "JTWROS, JOINT and Joint Tenants mean Joint", "ROLLOVER IRA, IRA-R and Rollover IRA mean IRA Rollover",
      "ROTH and ROTH IRA mean Roth IRA", "TRUST and TR mean Trust", "Anything else is rejected and reported, we will not guess"], []),
    (AC, "CUSTODIAN", [S("accounts.csv", "CUST_CD")], [step("CROSSWALK", workbook="crosswalks.xlsx", sheet="Custodians", key_column="CODE", value_column="CUSTODIAN_NAME", strict=True)],
     "Custodian code to name from the Custodians sheet.", 0.92, ["the Custodians sheet in the crosswalk workbook has the names"], []),
    (AC, "STATUS", [S("accounts.csv", "CLOSE_DT")], [step("CONDITIONAL", when={"column": "CLOSE_DT", "op": "BLANK"}, then="Open", **{"else": "Closed"})],
     "Open unless there is a close date.", 0.95, ["An account is Open unless it has a close date, then it is Closed"], []),
    (AC, "OPENED_ON", [S("accounts.csv", "OPEN_DT")], [step("DATE_CONVERT", input_formats=["DD-Mon-YYYY"])], "Dates like 10-Sep-2021 become year-month-day.", 0.9,
     ["Their dates look like 10-Sep-2021"], []),
    (AC, "CLOSED_ON", [S("accounts.csv", "CLOSE_DT")], [step("DATE_CONVERT", input_formats=["DD-Mon-YYYY"])], "The close date is kept.", 0.9,
     ["and we keep the close date"], []),
    (AC, "ADVISOR_ID", [S("accounts.csv", "ADV_REF")],
     [step("ENTITY_LOOKUP", entity=AD, match_columns=[S("advisors_system_a.csv", "ADV_ID"), S("advisors_system_b.csv", "EMP_NO")], return_field="ADVISOR_ID")],
     "The reference is either a system A ID or a system B employee number; both resolve to the merged advisor's ID.", 0.9,
     ["written either as a system A ID (ADV106) or as a system B employee number (E7003)", "use the system A ID"], []),
    (AC, "MODEL_ID", [S("accounts.csv", "MODEL_CD")], [step("DEFAULT_IF_BLANK", default="UNMANAGED")], "No model means UNMANAGED.", 0.95,
     ["If an account has no model, put UNMANAGED"], []),
    (AC, "REP_ID", [S("accounts.csv", "ACCT_NO"), S("advisors_system_a.csv", "BRANCH_CD")],
     [step("VENDOR_ENRICH", vendor="Rep ID vendor",
           request_columns=[S("accounts.csv", "ACCT_NO"), {"file": "advisors_system_a.csv", "column": "BRANCH_CD", "via": "the advisor on the account"}],
           return_file="vendor_return.csv", return_column="X_REF_CD",
           match_on=[{"request": S("accounts.csv", "ACCT_NO"), "return_column": "LOOKUP_ACCT"},
                     {"request": {"file": "advisors_system_a.csv", "column": "BRANCH_CD"}, "return_column": "LOOKUP_BRANCH"}],
           on_missing="BLANK_AND_REPORT")],
     "Account number and the advisor's branch code go to the vendor; the returned X_REF_CD is the rep ID.", 0.9,
     ["We take the account number from the accounts file and the branch code of that account's advisor, and send those two columns to the vendor",
      "there is a column called X_REF_CD, and that is what we use as the rep ID for the account", "Match the vendor's rows on both the account number and the branch code",
      "migrate the account anyway with a blank rep ID and tell us about it"],
     ["The advisor's branch code is the one on the merged advisor record."]),
    ("TARGET_ACCOUNT_OWNER", "ACCOUNT_ID", [S("account_owners.csv", "ACCT_NO")], [step("FILTER_BY_MIGRATED", entity=AC, field="ACCOUNT_ID")],
     "Owners are carried only for migrated accounts.", 0.9, ["but only for accounts we migrate"], []),

    (MD, "RISK_LEVEL", [S("models.csv", "RISK_LVL")], [step("VALUE_MAP", map=RISK, strict=True)], "Risk number to name.", 0.95,
     ["1 is Conservative, 2 is Moderately Conservative, 3 is Moderate, 4 is Growth and 5 is Aggressive"], []),
    ("TARGET_MODEL_HOLDING", "WEIGHT_PERCENT", [S("model_weights.csv", "ALLOC_PCT")],
     [step("SUM_CHECK", group_by=S("model_weights.csv", "MODEL_CD"), value=S("model_weights.csv", "ALLOC_PCT"), expected=100, on_fail="HOLD_GROUP")],
     "A model's weights must add up to 100, otherwise all its holdings are held back and reported.", 0.95,
     ["A model's weights must add up to exactly 100", "hold the whole model's holdings back and report it"], []),

    (TX, "*", [S("transactions_2024.csv", "TXN_ID"), S("transactions_2025.xlsx", "Ref")],
     [step("UNION_FILES", files=["transactions_2024.csv", "transactions_2025.xlsx"], note="Column names differ between the two files.")],
     "2024 CSV and 2025 workbook form one transaction list.", 0.93, ["2024 is a CSV and 2025 is an Excel workbook"], []),
    (TX, "TRANSACTION_ID", [S("transactions_2024.csv", "TXN_ID"), S("transactions_2025.xlsx", "Ref")], [step("COPY")], "Their reference is the ID.", 0.93,
     ["Keep their transaction reference as the ID"], []),
    (TX, "TRANSACTION_TYPE", [S("transactions_2024.csv", "TXN_TYPE_CD"), S("transactions_2025.xlsx", "Type")],
     [step("VALUE_MAP", map={"BUY": "Buy", "SEL": "Sell", "DIV": "Dividend", "FEE": "Fee", "Buy": "Buy", "Sell": "Sell", "Dividend": "Dividend", "Fee": "Fee"}, case_insensitive=True)],
     "Type codes to Buy, Sell, Dividend, Fee.", 0.95, ["The 2024 type codes are BUY, SEL, DIV and FEE; 2025 spells them Buy, Sell, Dividend and Fee"], []),
    (TX, "AMOUNT", [S("transactions_2024.csv", "AMT"), S("transactions_2025.xlsx", "Net Amount")], [step("NUMBER_CLEAN", strip_chars="$,", decimals=2, parentheses_negative=True)],
     "Remove $ and commas; brackets mean negative.", 0.95, ["amounts look like $1,234.50, and an amount in brackets such as (2,670.08) is negative"], []),
    (TX, "ACCOUNT_ID", [S("transactions_2024.csv", "ACCT_NO"), S("transactions_2025.xlsx", "Account")], [step("FILTER_BY_MIGRATED", entity=AC, field="ACCOUNT_ID")],
     "Transactions of accounts that were not migrated are held back and counted.", 0.93, ["Do not load transactions for accounts we did not migrate"], []),
]


MAPPINGS = [  # (table, field, [(file, column)...]): the one-to-one column choices the notes do not need to spell out
    (HH, "HOUSEHOLD_ID", [("hh_master.csv", "HH_ID")]),
    (CL, "CLIENT_ID", [("clients_individuals.csv", "CLIENT_NO"), ("clients_entities.csv", "CLIENT_NO")]),
    (CL, "FIRST_NAME", [("clients_individuals.csv", "FNAME")]), (CL, "LAST_NAME", [("clients_individuals.csv", "LNAME")]),
    (CL, "STATE", [("clients_individuals.csv", "ST"), ("clients_entities.csv", "ST")]),
    (MD, "MODEL_ID", [("models.csv", "MODEL_CD")]), (MD, "MODEL_NAME", [("models.csv", "MODEL_DESC")]), (MD, "STRATEGY", [("models.csv", "STRAT_TYPE")]),
    ("TARGET_MODEL_HOLDING", "MODEL_ID", [("model_weights.csv", "MODEL_CD")]), ("TARGET_MODEL_HOLDING", "SYMBOL", [("model_weights.csv", "TICKER")]),
    (AC, "ACCOUNT_ID", [("accounts.csv", "ACCT_NO")]), (AC, "HOUSEHOLD_ID", [("accounts.csv", "HH_ID")]),
    ("TARGET_ACCOUNT_OWNER", "CLIENT_ID", [("account_owners.csv", "CLIENT_NO")]), ("TARGET_ACCOUNT_OWNER", "OWNER_ROLE", [("account_owners.csv", "OWNER_ROLE")]),
    (TX, "TRADE_DATE", [("transactions_2024.csv", "TRADE_DT"), ("transactions_2025.xlsx", "Trade Date")]),
    (TX, "SYMBOL", [("transactions_2024.csv", "SYMBOL"), ("transactions_2025.xlsx", "Ticker")]),
    (TX, "QUANTITY", [("transactions_2024.csv", "QTY"), ("transactions_2025.xlsx", "Shares")]),
    (TX, "PRICE", [("transactions_2024.csv", "PRICE"), ("transactions_2025.xlsx", "Unit Price")]),
]


def build_mappings():
    out = [{"target_table": t, "target_field": f, "sources": [S(a, b) for a, b in srcs], "steps": [step("COPY")], "explanation": "Same meaning, copied across.",
            "confidence": 0.9, "evidence": [], "assumptions": [], "origin": "mapping"} for t, f, srcs in MAPPINGS]
    (HERE / "expected" / "golden_mappings.json").write_text(json.dumps(out, indent=1), encoding="utf-8")


def build():
    text = (HERE / "reference" / "migration_notes.txt").read_text(encoding="utf-8")
    segs = [s for s in rp.segment_document(text) if not s["heading"]]
    out = {}
    for table, field, sources, steps, expl, conf, quotes, assumptions in RULES:
        evidence = []
        for q in quotes:
            hit = next((s for s in segs if rp._norm(q) in rp._norm(s["text"])), None)
            if not hit:
                raise SystemExit(f"quote not found in the notes: {q!r}")
            evidence.append({"segment_text": hit["text"], "quote": q, "section": hit["section"]})
        section = evidence[0]["section"]
        out.setdefault(section, []).append({"target_table": table, "target_field": field, "sources": sources, "steps": steps, "explanation": expl,
                                            "confidence": conf, "evidence": evidence, "assumptions": assumptions})
    (HERE / "expected").mkdir(exist_ok=True)
    (HERE / "expected" / "golden_rules.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    build_mappings()
    print({k: len(v) for k, v in out.items()}, sum(len(v) for v in out.values()), "rules")


if __name__ == "__main__":
    build()
