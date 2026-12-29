"""Verify every factual claim the gloss makes to the model.

Why this exists: describe_table(gloss=True) tells the model things like "층 is
NULL on every 단독다가구 row" and "계 is the sum of the other two". The model
reasons from those sentences, so a wrong one does not merely mislead a reader —
it actively misleads the agent. One claim was already found false: 임대면적 does
not hold 연면적 for 단독다가구, in either 2011 or 2025.

Every check below states a claim, computes it, and says CONFIRMED, FALSE or
CHECK. Nothing is taken on trust, including the claims that sound obvious.

Needs no model, no GPU and no agent. Pure SQL against seoul.db.

Usage
    python check_gloss.py                  # writes gloss_check.md
    python check_gloss.py --table rent     # one table only
    python check_gloss.py --print          # also print to the terminal
"""
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("SEOUL_DB", os.path.join(HERE, "seoul.db"))
OUT = os.path.join(HERE, "gloss_check.md")


def connect():
    if not os.path.exists(DB):
        sys.exit(f"seoul.db not found at {DB}\n"
                 f"Put it beside this script, or set SEOUL_DB to its path.")
    return sqlite3.connect(f"file:{DB}?mode=ro", uri=True)


def one(con, sql):
    """Run a query that returns a single value."""
    try:
        row = con.execute(sql).fetchone()
        return row[0] if row else None
    except sqlite3.Error as e:
        return f"ERROR: {e}"


def rows(con, sql, limit=30):
    try:
        return con.execute(sql).fetchall()[:limit]
    except sqlite3.Error as e:
        return [("ERROR", str(e))]


def percentiles(con, table, value_col, group_col, group):
    """p50/p90/p99/max of a column within one group.

    Written out by hand because SQLite has no percentile function. Sorting the
    values and indexing is the same trick the median reference queries use.
    """
    sql = (f'SELECT "{value_col}" FROM "{table}" '
           f'WHERE "{group_col}" = ? AND "{value_col}" IS NOT NULL '
           f'ORDER BY "{value_col}"')
    try:
        vals = [r[0] for r in con.execute(sql, (group,))]
    except sqlite3.Error as e:
        return None
    if not vals:
        return None
    pick = lambda f: vals[int(f * (len(vals) - 1))]
    return len(vals), pick(0.5), pick(0.9), pick(0.99), vals[-1]


# --------------------------------------------------------------- the checks
#
# Each check is (claim, function). The function returns (verdict, detail).
# Verdicts: "CONFIRMED", "FALSE", "CHECK" (computed, needs a human decision).

def check_rent(con):
    out = []

    # --- "one COMPLETED lease contract per row, 2011-2025, duplicates removed"
    n = one(con, "SELECT count(*) FROM rent")
    lo = one(con, "SELECT min(접수년도) FROM rent")
    hi = one(con, "SELECT max(접수년도) FROM rent")
    raw = one(con, "SELECT count(*) FROM rent_raw")
    verdict = "CONFIRMED" if (lo == 2011 and hi == 2025) else "FALSE"
    out.append(("rent covers 2011–2025, one contract per row", verdict,
                f"{n:,} rows, 접수년도 {lo}–{hi}. rent_raw holds {raw:,}, so "
                f"{raw - n:,} rows were removed as duplicates "
                f"({100 * (raw - n) / raw:.1f}%)."))

    # --- 접수년도: "not always the year in 계약일"
    # 계약일 is stored as a number (pandas read it as int64), so the year is the
    # first four digits of its text form.
    mism = one(con, """SELECT count(*) FROM rent
                       WHERE 계약일 IS NOT NULL
                         AND substr(CAST(계약일 AS TEXT), 1, 4) <> CAST(접수년도 AS TEXT)""")
    yrs = rows(con, """SELECT substr(CAST(계약일 AS TEXT), 1, 4) AS y, count(*)
                       FROM rent WHERE 접수년도 = 2025 AND 계약일 IS NOT NULL
                       GROUP BY y ORDER BY y""")
    out.append(("접수년도 is not always the year in 계약일",
                "CONFIRMED" if isinstance(mism, int) and mism > 0 else "FALSE",
                f"{mism:,} rows disagree. For 접수년도 = 2025 the 계약일 years are: "
                + ", ".join(f"{y}: {c:,}" for y, c in yrs)))

    # --- 층: "NULL on every 단독다가구 row"
    # Two separate questions: are all 단독다가구 rows NULL, and are ONLY they?
    dan = one(con, "SELECT count(*) FROM rent WHERE 건물용도 = '단독다가구'")
    dan_null = one(con, """SELECT count(*) FROM rent
                           WHERE 건물용도 = '단독다가구' AND 층 IS NULL""")
    other_null = one(con, """SELECT count(*) FROM rent
                             WHERE 건물용도 <> '단독다가구' AND 층 IS NULL""")
    all_dan = dan == dan_null
    out.append(("층 is NULL on every 단독다가구 row",
                "CONFIRMED" if all_dan else "FALSE",
                f"{dan_null:,} of {dan:,} 단독다가구 rows have NULL 층."))
    out.append(("...and only on those rows",
                "CONFIRMED" if other_null == 0 else "FALSE",
                f"{other_null:,} rows of OTHER building types also have NULL 층. "
                f"If this is not zero, a query that drops NULL 층 is dropping "
                f"more than one building type, which the gloss does not say."))

    # --- 임대면적: "For 단독다가구 the source reports 연면적"
    # The claim means 단독다가구 figures should be far LARGER than the others.
    detail = []
    for use in ["아파트", "오피스텔", "연립다세대", "단독다가구"]:
        p = percentiles(con, "rent", "임대면적", "건물용도", use)
        if p:
            detail.append(f"{use}: n={p[0]:,} p50={p[1]:.1f} p90={p[2]:.1f} "
                          f"p99={p[3]:.1f} max={p[4]:.1f}")
    dan_med = percentiles(con, "rent", "임대면적", "건물용도", "단독다가구")
    apt_med = percentiles(con, "rent", "임대면적", "건물용도", "아파트")
    inflated = bool(dan_med and apt_med and dan_med[1] > apt_med[1] * 2)
    out.append(("임대면적 holds whole-building 연면적 for 단독다가구",
                "CONFIRMED" if inflated else "FALSE",
                "Median m² by building type — the claim requires 단독다가구 to be "
                "far larger than the rest:\n    " + "\n    ".join(detail)))

    # --- 임대료: "0 on every 전세 row"
    j = one(con, "SELECT count(*) FROM rent WHERE 전월세구분 = '전세'")
    j0 = one(con, """SELECT count(*) FROM rent
                     WHERE 전월세구분 = '전세' AND "임대료(만원)" = 0""")
    m0 = one(con, """SELECT count(*) FROM rent
                     WHERE 전월세구분 = '월세' AND "임대료(만원)" = 0""")
    out.append(("임대료 is 0 on every 전세 row",
                "CONFIRMED" if j == j0 else "FALSE",
                f"{j0:,} of {j:,} 전세 rows. Also {m0:,} 월세 rows have 0, "
                f"which the gloss does not mention."))

    # --- 전월세구분: "10 rows are NULL"
    nul = one(con, """SELECT count(*) FROM rent
                      WHERE 전월세구분 IS NULL OR trim(전월세구분) = ''""")
    out.append(("10 rows have no 전월세구분", "CHECK",
                f"{nul:,} rows are NULL or blank. The gloss says 10."))

    # --- 건물용도: four values, no 원룸
    vals = rows(con, """SELECT 건물용도, count(*) FROM rent
                        GROUP BY 1 ORDER BY 2 DESC""")
    has_oneroom = any("원룸" in str(v) for v, _ in vals)
    out.append(("건물용도 has four values and no 원룸 category",
                "CONFIRMED" if not has_oneroom and len(vals) <= 5 else "CHECK",
                ", ".join(f"{v}: {c:,}" for v, c in vals)))

    # --- 건물명: "NULL on 99.9% of 단독다가구 rows"
    bn = one(con, """SELECT count(*) FROM rent
                     WHERE 건물용도 = '단독다가구'
                       AND (건물명 IS NULL OR trim(건물명) = '')""")
    pct = 100 * bn / dan if dan else 0
    out.append(("건물명 is NULL on 99.9% of 단독다가구 rows",
                "CONFIRMED" if pct > 99 else "FALSE",
                f"{bn:,} of {dan:,} = {pct:.1f}%"))

    # --- 종전보증금: "only on 갱신 rows"
    prev = one(con, "SELECT count(*) FROM rent WHERE 종전보증금 IS NOT NULL")
    prev_new = one(con, """SELECT count(*) FROM rent
                           WHERE 종전보증금 IS NOT NULL
                             AND 신규계약구분 = '신규'""")
    out.append(("종전보증금 appears only on renewal rows",
                "CONFIRMED" if prev_new == 0 else "FALSE",
                f"{prev:,} rows have a 종전보증금; {prev_new:,} of them are "
                f"marked 신규 rather than 갱신."))
    return out


def check_park(con):
    out = []
    n = one(con, "SELECT count(*) FROM park")
    d = one(con, "SELECT count(DISTINCT 자치구명) FROM park")
    out.append(("park holds one self-reported park per row, 25 districts",
                "CONFIRMED" if d == 25 else "FALSE", f"{n:,} rows, {d} districts"))

    lo = one(con, "SELECT min(데이터기준일자) FROM park")
    hi = one(con, "SELECT max(데이터기준일자) FROM park")
    nd = one(con, "SELECT count(DISTINCT 데이터기준일자) FROM park")
    out.append(("park 데이터기준일자 runs 2023-08-18 to 2026-09-27 by district",
                "CHECK",
                f"{lo} to {hi}, {nd} distinct dates. This is error class 11 — "
                f"if nd is 1 the class does not exist."))

    # --- park vs park_stat: the same quantity from two sources
    # park is in m², park_stat in thousands of m², so park/1000 is comparable.
    cmp = rows(con, """SELECT p.자치구명,
                              round(sum(p.공원면적) / 1000.0, 1) AS self_reported,
                              k."면적_천㎡"                      AS city,
                              round(sum(p.공원면적) / 1000.0
                                    / nullif(k."면적_천㎡", 0), 3) AS ratio
                       FROM park p JOIN park_stat k USING (자치구명)
                       GROUP BY p.자치구명 ORDER BY ratio""", limit=30)
    worst = cmp[0] if cmp and cmp[0][0] != "ERROR" else None
    best = cmp[-1] if cmp and cmp[0][0] != "ERROR" else None
    out.append(("park and park_stat disagree about the same quantity",
                "CONFIRMED" if worst and best and worst[3] != best[3] else "CHECK",
                (f"self-reported / city ratio ranges from {worst[3]} ({worst[0]}) "
                 f"to {best[3]} ({best[0]}). Full table:\n    "
                 + "\n    ".join(f"{g}: self {s}, city {c}, ratio {r}"
                                 for g, s, c, r in cmp))
                if worst else "could not compare"))
    return out


def check_park_stat(con):
    n = one(con, "SELECT count(*) FROM park_stat")
    total = one(con, 'SELECT round(sum("면적_천㎡"), 1) FROM park_stat')
    return [("park_stat has one row per district for 2024, 천㎡ units",
             "CONFIRMED" if n == 25 else "FALSE",
             f"{n} rows, total {total:,} 천㎡. build_all expects 166,476.3, "
             f"which plus 서울대공원 (6,670) is the published 173,146.3.")]


def check_station(con):
    out = []
    n = one(con, "SELECT count(*) FROM station")
    d = one(con, "SELECT count(DISTINCT 역명) FROM station")
    out.append(("station has one station-line pair per row, 340 distinct 역명",
                "CONFIRMED" if d == 340 else "CHECK",
                f"{n} rows, {d} distinct 역명. The gloss says 340."))
    # An earlier gloss claimed that station is a single snapshot of 2026-06-30.
    # The data hold several reference dates (data inventory, section 5.12) and the
    # current gloss says so, so this claim is expected to come out FALSE. The check
    # is kept to show how the claim was tested.
    nd = one(con, "SELECT count(DISTINCT 데이터기준일자) FROM station")
    when = one(con, "SELECT min(데이터기준일자) FROM station")
    out.append(("station is a single snapshot, 2026-06-30",
                "CONFIRMED" if nd == 1 else "FALSE",
                f"{nd} distinct date(s), earliest {when}"))
    cols = [r[1] for r in con.execute('PRAGMA table_info("station")')]
    out.append(("station has 운영기관명", "CONFIRMED" if "운영기관명" in cols
                else "FALSE", "columns: " + ", ".join(cols)))
    return out


def check_population(con):
    out = []
    lo = one(con, "SELECT min(연도) FROM population")
    hi = one(con, "SELECT max(연도) FROM population")
    n = one(con, "SELECT count(*) FROM population")
    out.append(("population covers 2014–2025 annually",
                "CONFIRMED" if (lo == 2014 and hi == 2025) else "FALSE",
                f"{n:,} rows, {lo}–{hi}. 25 districts x 12 years x 3 types x 22 "
                f"bands = 19,800."))

    # --- "계 is the sum of the other two" — NINE reference answers depend on this
    bad = one(con, """SELECT count(*) FROM (
                        SELECT 자치구명, 연도,
                               sum(CASE WHEN 인구구분 =  '계' THEN 인구수 ELSE 0 END) AS whole,
                               sum(CASE WHEN 인구구분 <> '계' THEN 인구수 ELSE 0 END) AS parts
                        FROM population WHERE 연령대 = '합계'
                        GROUP BY 자치구명, 연도 HAVING whole <> parts)""")
    out.append(("계 equals 한국인 + 등록외국인",
                "CONFIRMED" if bad == 0 else "FALSE",
                f"{bad} district-year groups disagree. Nine reference answers "
                f"read the 계 row instead of summing the parts, so a non-zero "
                f"here makes those nine wrong."))

    bad2 = one(con, """SELECT count(*) FROM (
                         SELECT 자치구명, 연도, 인구구분,
                                sum(CASE WHEN 연령대 =  '합계' THEN 인구수 ELSE 0 END) AS whole,
                                sum(CASE WHEN 연령대 <> '합계' THEN 인구수 ELSE 0 END) AS parts
                         FROM population
                         GROUP BY 자치구명, 연도, 인구구분 HAVING whole <> parts)""")
    out.append(("합계 equals the sum of the 21 age bands",
                "CONFIRMED" if bad2 == 0 else "FALSE",
                f"{bad2} groups disagree."))

    for y, expected in ((2014, 10_369_593), (2025, 9_579_177)):
        got = one(con, f"""SELECT sum(인구수) FROM population
                           WHERE 인구구분 = '계' AND 연령대 = '합계' AND 연도 = {y}""")
        out.append((f"Seoul's population in {y} is {expected:,}",
                    "CONFIRMED" if got == expected else "CHECK",
                    f"got {got:,}" if isinstance(got, int) else str(got)))
    return out


def check_crime(con):
    out = []
    lo = one(con, "SELECT min(연도) FROM crime")
    hi = one(con, "SELECT max(연도) FROM crime")
    n = one(con, "SELECT count(*) FROM crime")
    out.append(("crime covers 2014–2025", "CONFIRMED" if (lo == 2014 and hi == 2025)
                else "FALSE", f"{n:,} rows, {lo}–{hi}"))

    # --- "소계 is the sum of the other five" — five reference answers depend on it
    bad = one(con, """SELECT count(*) FROM (
                        SELECT 자치구명, 연도,
                               sum(CASE WHEN 범죄유형 =  '소계' THEN 발생건수 ELSE 0 END) AS whole,
                               sum(CASE WHEN 범죄유형 <> '소계' THEN 발생건수 ELSE 0 END) AS parts
                        FROM crime GROUP BY 자치구명, 연도 HAVING whole <> parts)""")
    out.append(("소계 equals the sum of the five categories",
                "CONFIRMED" if bad == 0 else "FALSE",
                f"{bad} district-year groups disagree. Five reference answers "
                f"read the 소계 row, so a non-zero here makes those wrong."))

    over = one(con, """SELECT count(*) FROM crime
                       WHERE 범죄유형 = '소계' AND 검거건수 > 발생건수""")
    out.append(("검거건수 can exceed 발생건수",
                "CONFIRMED" if over else "FALSE",
                f"{over} district-years have more arrests than offences"))
    return out


CHECKS = {"rent": check_rent, "park": check_park, "park_stat": check_park_stat,
          "station": check_station, "population": check_population,
          "crime": check_crime}


def main():
    args = sys.argv[1:]
    only = args[args.index("--table") + 1] if "--table" in args else None

    con = connect()
    out = ["# Gloss check", "",
           f"database: `{DB}`", "",
           "Every factual claim `describe_table(gloss=True)` makes to the model, "
           "computed against the data. The model reasons from these sentences, so "
           "a wrong one misleads the agent rather than only a reader.", "",
           "| verdict | meaning |", "|---|---|",
           "| CONFIRMED | the claim holds |",
           "| FALSE | the claim does not hold — fix the gloss before any run |",
           "| CHECK | computed, but the decision is yours |", ""]

    tally = {}
    for table, fn in CHECKS.items():
        if only and table != only:
            continue
        out += [f"## {table}", ""]
        for claim, verdict, detail in fn(con):
            tally[verdict] = tally.get(verdict, 0) + 1
            out += [f"**{verdict}** — {claim}", "", f"    {detail}", ""]
            if "--print" in args:
                print(f"{verdict:10} {claim}")
    con.close()

    summary = "  ·  ".join(f"{v}: {n}" for v, n in sorted(tally.items()))
    out.insert(4, f"**{summary}**")
    out.insert(5, "")

    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print(f"\n{summary}")
    print(f"written: {OUT}")


if __name__ == "__main__":
    main()
