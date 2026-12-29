"""The four agent tools, callable by hand from the terminal.

In the final system agent4.py imports this module. It holds the four tool
functions, the notes in GLOSS, and the path of the database.

This exists so that the manual feasibility study sends the model exactly what
the finished agent will send it. Querying the database in a GUI and pasting a
tidy table would test something the agent never does.

Usage
    python tools.py list_tables
    python tools.py describe_table rent
    python tools.py describe_table rent --gloss
    python tools.py sample_values rent 건물용도
    python tools.py run_sql "SELECT count(*) FROM rent"

Each command prints the tool's return value and nothing else, so the output
can be pasted straight into the conversation.
"""
import os
import sqlite3
import sys

# Where the database is.
#
# Was an absolute Windows path, which meant the project only ran on one machine.
# Now it is found relative to THIS file, so the project works wherever the folder
# sits — the laptop or the GPU server — as long as seoul.db is beside
# tools.py. Setting SEOUL_DB overrides it, for the case where the database has to
# live on a different disk from the code.
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("SEOUL_DB", os.path.join(HERE, "seoul.db"))

# rent holds the de-duplicated rows; the 447,647 duplicated 2025 rows live in
# rent_raw, which is not listed here. run_sql could still reach rent_raw by name,
# but no model will invent that name, whereas "rent" is the obvious guess and now
# lands on the right data.
VISIBLE = ["rent", "park", "park_stat", "station", "population", "crime"]

# sample_values on 건물명 would return hundreds of thousands of values and fill
# the context window, so every call is capped and the true count reported.
SAMPLE_LIMIT = 20

# How many rows run_sql returns before truncating. The agent has to be able to
# tell "this is all of it" from "this is the start of it", so the cut is stated.
ROW_LIMIT = 50

# One row per table: a sentence about the table, then one per column that needs
# more than its name. Columns absent from this dict are printed with name only.
# describe_table(gloss=True) prints these notes. agent4.py also places them
# beside each column in the system prompt. check_gloss.py recomputes the main
# claims from the database.
GLOSS = {
    "rent": (
        "one COMPLETED lease contract per row, 2011–2025, duplicates removed "
        "from 2025. These are transactions that happened, not properties "
        "currently available, so the table cannot say what is on the market",
        {
            "접수년도": "year the contract was filed. Differs from the 계약일 "
                        "year on 605,634 rows (8.9%), because filings lag: the "
                        "2012 file holds contracts dated 2011.",
            "자치구명": "district, one of 25. The join key.",
            "법정동명": "neighbourhood (dong) inside the district",
            "층": "floor. NULL on all 2,013,608 단독다가구 rows, and also on "
                  "17,958 연립다세대 and 36 아파트 rows, so dropping NULL 층 "
                  "removes more than one building type.",
            "계약일": "contract date, YYYYMMDD",
            "전월세구분": "전세 = deposit only · 월세 = monthly rent. 10 rows are NULL.",
            "임대면적": "contracted area in m²",
            "보증금(만원)": "deposit, units of 10,000 KRW",
            "임대료(만원)": "monthly rent, units of 10,000 KRW. 0 on 3,752,759 "
                            "of 3,753,028 전세 rows; 269 전세 rows carry a "
                            "non-zero rent and 484 월세 rows carry 0.",
            "건물명": "building name. NULL on 99.9% of 단독다가구 rows.",
            "건물용도": "아파트 · 오피스텔 · 연립다세대 · 단독다가구. There is no 원룸 "
                        "category: the convention used here is 임대면적 < 30 with "
                        "건물용도 in (오피스텔, 연립다세대).",
            "계약기간": "lease period as free text, e.g. 26.02~28.02",
            "종전보증금": "the previous contract's deposit. Present on all "
                          "583,936 갱신 rows but ALSO on 701,561 rows marked "
                          "신규, so it does not identify renewals.",
            "종전임대료": "the previous contract's rent; same caveat as 종전보증금",
            "신규계약구분": "신규 or 갱신 on 2.16M rows, NULL on 4.61M, and "
                            "1,278 rows hold the numbers 1.0 or 2.0 instead of "
                            "either label.",
        },
    ),
    "park": (
        "one park per row, self-reported by each district",
        {
            "자치구명": "district, one of 25. The join key.",
            "공원면적": "area in m². Note park_stat uses 천㎡ instead.",
            "운동시설": "free text, written differently by every district",
            "데이터기준일자": "reference date, 2023-08-18 to 2026-09-27 depending "
                              "on the district",
        },
    ),
    "park_stat": (
        "one district per row, compiled centrally by the city for 2024",
        {
            "자치구명": "district, one of 25. The join key.",
            "면적_천㎡": "total park area in THOUSANDS of m². Use this table, not "
                         "park, for any comparison between districts.",
        },
    ),
    "station": (
        "one station-line pair per row, 340 distinct 역명",
        {
            "자치구명": "district, one of 25. The join key.",
            "역명": "station name. A transfer station appears once per line, so "
                    "count(DISTINCT 역명) and count(*) differ.",
            "데이터기준일자": "16 different values, not one snapshot: most "
                              "common 2024-12-31 (261 rows), then 2025-04-08 "
                              "(66). 7 rows are NULL and 6 hold the placeholder "
                              "1900-01-00. Formats are mixed "
                              "(2026-06-18 00:00:00 vs 2024-12-31).",
        },
    ),
    "population": (
        "one row per district, year, population type and age band, 2014–2025",
        {
            "자치구명": "district, one of 25. The join key.",
            "연도": "2014 to 2025",
            "인구구분": "계 · 한국인 · 등록외국인, where 계 is the sum of the other "
                        "two. Summing across this column doubles the population.",
            "연령대": "합계 plus 21 five-year bands. 합계 is the total of the bands, "
                      "so summing across this column doubles the population again.",
        },
    ),
    "crime": (
        "one row per district, year and crime category, 2014–2025",
        {
            "자치구명": "district, one of 25. The join key.",
            "연도": "2014 to 2025",
            "범죄유형": "소계 plus five categories, where 소계 is the sum of the "
                        "other five. Summing across this column doubles the count.",
            "발생건수": "offences recorded",
            "검거건수": "arrests. Can exceed 발생건수, because an arrest may relate "
                        "to an offence from an earlier year.",
        },
    ),
}


def connect():
    # A clearer failure than SQLite's own if the database is not where expected,
    # which is the first thing to go wrong after moving the project to a server.
    if not os.path.exists(DB):
        raise FileNotFoundError(
            f"seoul.db not found at {DB}\n"
            f"Put seoul.db in the same folder as tools.py, or set SEOUL_DB to "
            f"its full path.")
    # read-only, so a mistyped query during the study cannot damage the database
    return sqlite3.connect(f"file:{DB}?mode=ro", uri=True)


def list_tables():
    return "\n".join(VISIBLE)


def describe_table(table, gloss=False):
    if table not in VISIBLE:
        return f"no such table: {table}"
    con = connect()
    # PRAGMA asks SQLite for the real column list, so this cannot drift out of
    # date the way a hand-written list would
    cols = [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]
    n = con.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
    con.close()

    if not gloss:                       # gloss off: names only
        return f"{table} — {n:,} rows\n" + "\n".join(cols)

    summary, notes = GLOSS.get(table, ("", {}))
    lines = [f"{table} — {summary}. {n:,} rows."]
    for c in cols:
        lines.append(f"{c}" + (f" · {notes[c]}" if c in notes else ""))
    return "\n".join(lines)


def sample_values(table, column):
    if table not in VISIBLE:
        return f"no such table: {table}"
    con = connect()
    try:
        total = con.execute(
            f'SELECT count(DISTINCT "{column}") FROM "{table}"').fetchone()[0]
        # ordered by frequency, so the 20 shown are the 20 that matter
        rows = con.execute(
            f'SELECT "{column}", count(*) FROM "{table}" '
            f'GROUP BY 1 ORDER BY 2 DESC LIMIT {SAMPLE_LIMIT}').fetchall()
    except sqlite3.Error as e:
        con.close()
        return str(e)
    con.close()
    out = [f"{v!r}  ({c:,} rows)" for v, c in rows]
    if total > SAMPLE_LIMIT:
        out.append(f"... {total:,} distinct values in total, "
                   f"{SAMPLE_LIMIT} most frequent shown")
    else:
        out.append(f"{total:,} distinct values in total, all shown")
    return "\n".join(out)


def run_sql(query):
    con = connect()
    try:
        cur = con.execute(query)
        rows = cur.fetchall()
        header = [d[0] for d in cur.description] if cur.description else []
    except sqlite3.Error as e:
        con.close()
        # the database's own wording goes back unchanged, because it names the
        # fault more precisely than anything this program could write
        return str(e)
    con.close()

    if not rows:
        return "[]"
    out = [" | ".join(header)] if header else []
    for r in rows[:ROW_LIMIT]:
        out.append(" | ".join("NULL" if v is None else str(v) for v in r))
    if len(rows) > ROW_LIMIT:
        out.append(f"... {len(rows):,} rows in total, first {ROW_LIMIT} shown")
    return "\n".join(out)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    cmd = args[0]
    if cmd == "list_tables":
        print(list_tables())
    elif cmd == "describe_table":
        print(describe_table(args[1], gloss="--gloss" in args))
    elif cmd == "sample_values":
        print(sample_values(args[1], args[2]))
    elif cmd == "run_sql":
        print(run_sql(args[1]))
    else:
        sys.exit(f"unknown command: {cmd}\n{__doc__}")
