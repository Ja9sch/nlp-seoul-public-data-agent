"""Run every reference query in questions.md against the real database.

Why this exists: the agent's score is the agent's answer compared with the
reference answer. If a reference query is wrong, the score is meaningless, and
it is wrong in a direction no amount of agent work will fix. So the answer key
gets checked before anything is scored against it.

This needs no model, no GPU and no agent. It is pure SQL against seoul.db.

Usage
    python verify_questions.py                 # writes verification.md
    python verify_questions.py --only T4       # just the tier-4 questions
    python verify_questions.py --sanity         # schema checks only, no queries

The output file lists, per question: the question, the query, the answer the
query produced, and how long it took. Anything suspicious is flagged, because
a query that runs without error can still be answering the wrong question.
"""
import os
import re
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("SEOUL_DB", os.path.join(HERE, "seoul.db"))
QUESTIONS = os.path.join(HERE, "questions.md")
OUT = os.path.join(HERE, "verification.md")

# A query slower than this is flagged. Not an error — but the agent has a
# timeout, so a reference query taking 30s tells us the agent will never
# finish that question.
SLOW_SECONDS = 2.0

# How many result rows to print per question. Long results are a review
# problem, not a correctness problem, so they are cut and the cut is stated.
SHOW_ROWS = 15

# The questions.md text after this heading is commentary, not questions. The
# core-set table there mentions question numbers in cells, which would
# otherwise be parsed as questions with no query.
STOP_AT = "# Choosing the core set"

# Columns whose values must be exactly what the gloss claims, because every
# reference query filters on them. If a label is spelled differently in the
# data than in the query, the query silently returns nothing or returns a
# doubled total — the two failures this script exists to catch.
SUBTOTAL_COLUMNS = [
    ("population", "인구구분"),
    ("population", "연령대"),
    ("crime", "범죄유형"),
    ("rent", "전월세구분"),
    ("rent", "건물용도"),
]

# Every table that reference queries group by district. If any of these has 26
# distinct districts instead of 25, there is a city-total row in it and every
# SUM across districts in the answer key is double-counted.
DISTRICT_TABLES = ["rent", "park", "park_stat", "station", "population", "crime"]


def connect():
    """Open the database read-only, so a mistake here cannot damage it."""
    if not os.path.exists(DB):
        sys.exit(f"seoul.db not found at {DB}\n"
                 f"Put it beside this script, or set SEOUL_DB to its path.")
    return sqlite3.connect(f"file:{DB}?mode=ro", uri=True)


# ---------------------------------------------------------------- parsing

def parse_questions(path):
    """Pull every question out of questions.md.

    Returns a list of dicts: id, text, body, sql (or None).
    Reads the file rather than holding a second copy of the questions, so the
    two can never drift apart.
    """
    with open(path, encoding="utf-8") as f:
        doc = f.read()

    # drop the commentary section at the end
    if STOP_AT in doc:
        doc = doc.split(STOP_AT)[0]

    # Every question starts with **T<tier>-<number>** followed by " · " and the
    # italic question text. The separator is required because prose elsewhere in
    # the file refers to questions by number in bold too, and those mentions are
    # not questions.
    marks = list(re.finditer(r"\*\*(T\d-\d\d)\*\* · ", doc))
    out = []
    for i, m in enumerate(marks):
        start = m.start()
        end = marks[i + 1].start() if i + 1 < len(marks) else len(doc)
        block = doc[start:end]

        # the question itself is the italic text right after the marker
        q = re.search(r"\*\*T\d-\d\d\*\*\s*·\s*\*(.+?)\*", block, re.DOTALL)
        text = " ".join(q.group(1).split()) if q else "(question text not found)"

        # the reference query, if there is one
        s = re.search(r"```sql\n(.*?)```", block, re.DOTALL)
        sql = s.group(1).strip() if s else None

        out.append({"id": m.group(1), "text": text, "sql": sql})
    return out


# ---------------------------------------------------------------- running

def run(con, sql):
    """Run one query. Returns (header, rows, seconds, error)."""
    t0 = time.time()
    try:
        cur = con.execute(sql)
        rows = cur.fetchall()
        header = [d[0] for d in cur.description] if cur.description else []
    except sqlite3.Error as e:
        return [], [], time.time() - t0, str(e)
    return header, rows, time.time() - t0, None


def flags_for(rows, seconds, error):
    """Decide what is suspicious about a result.

    A query can run cleanly and still be wrong. These are the shapes that mean
    'look at this one by hand', not 'this crashed'.
    """
    if error:
        return ["ERROR"]
    f = []
    if not rows:
        # no rows at all — usually a filter that matches nothing, e.g. a
        # subtotal label spelled differently than the query assumes
        f.append("EMPTY")
    elif len(rows) == 1 and len(rows[0]) == 1:
        v = rows[0][0]
        if v is None:
            f.append("NULL")          # the join found nothing, or SUM of nothing
        elif v == 0:
            f.append("ZERO")          # could be true, could be a wrong filter
    if seconds > SLOW_SECONDS:
        f.append(f"SLOW {seconds:.1f}s")
    return f


def format_rows(header, rows):
    """Print a result the way run_sql does, so it is comparable with the logs."""
    if not rows:
        return "[]"
    lines = [" | ".join(header)] if header else []
    for r in rows[:SHOW_ROWS]:
        lines.append(" | ".join("NULL" if v is None else str(v) for v in r))
    if len(rows) > SHOW_ROWS:
        lines.append(f"... {len(rows):,} rows in total, first {SHOW_ROWS} shown")
    return "\n".join(lines)


# ---------------------------------------------------------------- sanity

def sanity(con):
    """Check the facts every reference query depends on.

    This runs first because it can invalidate the whole answer key at once. If
    population has a city-total row, it does not matter how carefully any
    individual query was written.
    """
    out = ["## Schema checks", "",
           "These are the facts the reference queries assume. If one is wrong, "
           "the queries that depend on it are wrong too.", "",
           "### Rows and districts per table", "",
           "| table | rows | distinct 자치구명 |", "|---|---|---|"]

    for t in DISTRICT_TABLES:
        try:
            n = con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
            d = con.execute(
                f'SELECT count(DISTINCT 자치구명) FROM "{t}"').fetchone()[0]
            # 25 is correct; anything else means a total row or a missing district
            mark = "" if d == 25 else "  ← **not 25**"
            out.append(f"| {t} | {n:,} | {d}{mark} |")
        except sqlite3.Error as e:
            out.append(f"| {t} | — | error: {e} |")

    out += ["", "### Subtotal labels", "",
            "Every reference query filters these out. A label spelled "
            "differently in the data than in the query gives an empty result "
            "or a doubled total.", ""]

    for table, col in SUBTOTAL_COLUMNS:
        try:
            rows = con.execute(
                f'SELECT "{col}", count(*) FROM "{table}" '
                f'GROUP BY 1 ORDER BY 2 DESC').fetchall()
            vals = ", ".join(f"{v!r} ({c:,})" for v, c in rows)
            out.append(f"- **{table}.{col}** — {vals}")
        except sqlite3.Error as e:
            out.append(f"- **{table}.{col}** — error: {e}")

    out += ["", "### Do the subtotals equal the parts?", "",
            "Every reference query now reads the pre-computed subtotal rows "
            "(인구구분 = '계', 연령대 = '합계', 범죄유형 = '소계') instead of "
            "summing the parts. That is only safe if the two agree. A mismatch "
            "here means those reference answers are wrong, so this is the most "
            "important check in the file.", ""]

    # 계 should equal 한국인 + 등록외국인, for each district and year
    checks = [
        ("population · 계 vs 한국인 + 등록외국인",
         """SELECT COUNT(*) FROM (
              SELECT 자치구명, 연도,
                     SUM(CASE WHEN 인구구분 =  '계' THEN 인구수 ELSE 0 END) AS whole,
                     SUM(CASE WHEN 인구구분 <> '계' THEN 인구수 ELSE 0 END) AS parts
              FROM population WHERE 연령대 = '합계'
              GROUP BY 자치구명, 연도
              HAVING whole <> parts)"""),
        ("population · 합계 vs the sum of the age bands",
         """SELECT COUNT(*) FROM (
              SELECT 자치구명, 연도, 인구구분,
                     SUM(CASE WHEN 연령대 =  '합계' THEN 인구수 ELSE 0 END) AS whole,
                     SUM(CASE WHEN 연령대 <> '합계' THEN 인구수 ELSE 0 END) AS parts
              FROM population
              GROUP BY 자치구명, 연도, 인구구분
              HAVING whole <> parts)"""),
        ("crime · 소계 vs the sum of the categories",
         """SELECT COUNT(*) FROM (
              SELECT 자치구명, 연도,
                     SUM(CASE WHEN 범죄유형 =  '소계' THEN 발생건수 ELSE 0 END) AS whole,
                     SUM(CASE WHEN 범죄유형 <> '소계' THEN 발생건수 ELSE 0 END) AS parts
              FROM crime
              GROUP BY 자치구명, 연도
              HAVING whole <> parts)"""),
    ]
    for label, sql in checks:
        try:
            n = con.execute(sql).fetchone()[0]
            if n == 0:
                out.append(f"- **{label}** — agree everywhere")
            else:
                out.append(f"- **{label}** — **{n} groups disagree** "
                           f"← the queries that read the subtotal are wrong")
        except sqlite3.Error as e:
            out.append(f"- **{label}** — could not check: {e}")

    return "\n".join(out)


# ---------------------------------------------------------------- main

def main():
    args = sys.argv[1:]

    only = None
    if "--only" in args:
        only = args[args.index("--only") + 1]   # e.g. T4, or T4-07

    con = connect()
    parts = [f"# Reference answer verification", "",
             f"database: `{DB}`", ""]
    parts.append(sanity(con))

    if "--sanity" in args:
        parts.append("")
        parts.append("Query run skipped (`--sanity`).")
        write(parts)
        return

    questions = parse_questions(QUESTIONS)
    if only:
        questions = [q for q in questions if q["id"].startswith(only)]

    with_sql = [q for q in questions if q["sql"]]
    without = [q for q in questions if not q["sql"]]

    results = []
    for q in with_sql:
        header, rows, secs, error = run(con, q["sql"])
        q.update(header=header, rows=rows, secs=secs, error=error,
                 flags=flags_for(rows, secs, error))
        results.append(q)
        # progress on the terminal, so a slow run does not look hung
        mark = ",".join(q["flags"]) or "ok"
        print(f"{q['id']}  {secs:5.2f}s  {mark}")

    con.close()

    # --- summary first, so the file opens on what needs attention
    flagged = [q for q in results if q["flags"]]
    parts += ["", "## Summary", "",
              f"- {len(results)} reference queries run",
              f"- {len(results) - len(flagged)} clean",
              f"- {len(flagged)} flagged for review",
              f"- {len(without)} questions with no reference query "
              f"(scored by hand)", ""]

    if flagged:
        parts += ["| question | flags |", "|---|---|"]
        for q in flagged:
            parts.append(f"| {q['id']} | {', '.join(q['flags'])} |")
        parts.append("")

    # --- the questions that cannot be auto-scored
    parts += ["## Hand-scored questions", "",
              "No reference query, by design. These are scored on method, "
              "not on matching rows.", ""]
    for q in without:
        parts.append(f"- **{q['id']}** · {q['text']}")
    parts.append("")

    # --- every query and its answer, for reading through
    parts += ["## Every reference query and its answer", ""]
    for q in results:
        head = f"### {q['id']} — {q['text']}"
        if q["flags"]:
            head += f"  ·  **{', '.join(q['flags'])}**"
        parts += [head, "", "```sql", q["sql"], "```", ""]
        if q["error"]:
            parts += [f"**SQL error:** {q['error']}", ""]
        else:
            parts += [f"answer ({q['secs']:.2f}s):", "",
                      "```", format_rows(q["header"], q["rows"]), "```", ""]

    write(parts)


def write(parts):
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(parts) + "\n")
    print(f"\nwritten: {OUT}")


if __name__ == "__main__":
    main()
