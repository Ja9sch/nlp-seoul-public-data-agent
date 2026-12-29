"""
Build seoul.db from the original downloaded files.

Put every file you downloaded (rent files unzipped) into the folder `data` next to
this script, or set DATA_DIR below.
Filenames do not matter: each file is identified by looking at its contents.

Creates six tables the agent sees, plus one it does not:
    rent        lease contracts 2011-2025, with the 2025 duplicates removed
    rent_raw    the same rows exactly as published; kept only so the duplicate
                analysis stays reproducible, and never listed to the agent
    park        individual parks, self-reported per district
    park_stat   park totals per district, compiled centrally by the city
    station     subway stations in Seoul
    population  registered population by district, year, age band and type
    crime       five major crimes by district and year

Needs pandas and openpyxl (for the station .xlsx). Run:  python build_all.py
The source files and where they come from are listed in the README.
"""
import csv, glob, io, os, re, sqlite3, sys
import pandas as pd

# ----------------------------------------------------------------- settings
# DATA_DIR holds the downloaded source files: the folder `data` next to this script.
# DB_PATH is where seoul.db is written: next to this script, or the path in the
# environment variable SEOUL_DB. A file that already exists at DB_PATH is deleted
# when the build starts, so do not point it at a database to keep.
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
DB_PATH  = os.environ.get("SEOUL_DB", os.path.join(HERE, "seoul.db"))

GU = {"11110": "종로구", "11140": "중구", "11170": "용산구", "11200": "성동구",
      "11215": "광진구", "11230": "동대문구", "11260": "중랑구", "11290": "성북구",
      "11305": "강북구", "11320": "도봉구", "11350": "노원구", "11380": "은평구",
      "11410": "서대문구", "11440": "마포구", "11470": "양천구", "11500": "강서구",
      "11530": "구로구", "11545": "금천구", "11560": "영등포구", "11590": "동작구",
      "11620": "관악구", "11650": "서초구", "11680": "강남구", "11710": "송파구",
      "11740": "강동구"}


def read_text(path):
    """Korean portal files are CP949, except a few that are UTF-8 with a BOM."""
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def classify(path):
    """Decide what a file is by reading the first few lines, not the name."""
    # The database may sit in the same folder as the sources. Skip it by name:
    # every other file here is read whole to identify it, and reading a 2 GB
    # database to conclude it is not a CSV wastes the memory for nothing.
    if path.lower().endswith((".db", ".db-journal", ".db-wal", ".sqlite")):
        return None
    if path.lower().endswith(".xlsx"):
        try:
            if "표준데이터 역사" in pd.ExcelFile(path).sheet_names:
                return "station"
        except Exception:
            pass
        return None
    txt = read_text(path)
    if txt is None:
        return None
    head = "\n".join(txt.split("\n")[:6])
    if head.startswith("관리번호,공원명"):
        return "park"
    if "접수년도" in head and "전월세구분" in head:
        return "rent"
    if "13999001" in head or "등록외국인" in head:
        return "population"
    if "살인" in head and "자치구별" in head:
        return "crime"
    if "공원수" in head and "자치구별" in head:
        return "park_stat"
    return None


# ----------------------------------------------------------------- scan
files = [p for p in glob.glob(os.path.join(DATA_DIR, "**", "*"), recursive=True)
         if os.path.isfile(p)]
found = {}
for p in files:
    kind = classify(p)
    if kind:
        found.setdefault(kind, []).append(p)

print("Files found in", DATA_DIR)
for k in ("rent", "park", "park_stat", "station", "population", "crime"):
    print(f"  {k:11s} {len(found.get(k, [])):3d}")
missing = [k for k in ("rent", "park", "park_stat", "station", "population", "crime")
           if not found.get(k)]
if missing:
    sys.exit(f"\nMissing: {', '.join(missing)}. Check they are in the folder.")

# these four must be exactly one file each; two means an old download is still there
for k in ("population", "station", "park_stat", "crime"):
    if len(found[k]) > 1:
        names = "\n    ".join(os.path.basename(p) for p in found[k])
        sys.exit(f"\nFound {len(found[k])} {k} files. Keep one and delete the rest:"
                 f"\n    {names}")

# start from an empty database: this deletes any existing file at DB_PATH
if os.path.exists(DB_PATH):
    os.remove(DB_PATH)
con = sqlite3.connect(DB_PATH)

# ----------------------------------------------------------------- rent
print("\nrent")
first, total = True, 0
for f in sorted(found["rent"]):
    m = re.search(r"(20\d{2})", os.path.basename(f))
    year = m.group(1) if m else "?"
    enc = "utf-8-sig" if open(f, "rb").read(4).startswith(b"\xef\xbb\xbf") else "cp949"
    n = 0
    # chunked: a one-million-row file does not have to fit in memory
    for chunk in pd.read_csv(f, encoding=enc, low_memory=False, chunksize=200_000):
        chunk.to_sql("rent_raw", con, if_exists="replace" if first else "append",
                     index=False)
        first = False
        n += len(chunk)
    total += n
    print(f"  {year} {enc:10s} {n:9,d}")
print(f"  total {total:,}")

# ----------------------------------------------------------------- park
rows, seen = [], set()
for f in sorted(found["park"]):
    rs = list(csv.DictReader(io.StringIO(read_text(f))))
    code = rs[0]["관리번호"].split("-")[0]
    if code in seen:            # the same district may have been downloaded twice
        continue
    seen.add(code)
    for r in rs:
        rows.append({
            "자치구코드": code, "자치구명": GU[code],
            "관리번호": r["관리번호"], "공원명": r["공원명"].strip(),
            "공원구분": r["공원구분"],
            # the road-name address is blank in most rows, so use the lot address
            "소재지주소": (r["소재지지번주소"] or r["소재지도로명주소"] or "").strip(),
            "위도": pd.to_numeric(r["위도"], errors="coerce"),
            "경도": pd.to_numeric(r["경도"], errors="coerce"),
            "공원면적": pd.to_numeric(r["공원면적"], errors="coerce"),
            "운동시설": r["공원보유시설(운동시설)"],
            "유희시설": r["공원보유시설(유희시설)"],
            "편익시설": r["공원보유시설(편익시설)"],
            "교양시설": r["공원보유시설(교양시설)"],
            "기타시설": r["공원보유시설(기타시설)"],
            "지정고시일": r["지정고시일"], "관리기관명": r["관리기관명"],
            "데이터기준일자": r["데이터기준일자"]})
pd.DataFrame(rows).to_sql("park", con, index=False)
print(f"\npark       {len(rows):,} rows, {len(seen)} districts")

# ----------------------------------------------------------------- park_stat
rs = list(csv.reader(io.StringIO(read_text(found["park_stat"][0]))))
grp = [re.sub(r"^\d+ ", "", c).strip() for c in rs[1]]
meas = rs[4]
out = []
for r in rs[5:]:
    gu = re.sub(r"^\d+ ", "", r[1]).strip()
    if gu in ("소계", "서울대공원"):      # Seoul total, and a facility that is not a district
        continue
    rec = {"자치구명": gu}
    for i in range(2, len(r)):
        v = r[i].strip() or None
        if v == "-":
            v = None
        if grp[i] == "합계" and "공원수" in meas[i] and "중복" not in meas[i]:
            rec["공원수"] = v
        if grp[i] == "합계" and "면적" in meas[i]:
            rec["면적_천㎡"] = v
        if grp[i] == "자연공원(국립)" and "면적" in meas[i]:
            rec["자연공원_천㎡"] = v
        if grp[i] == "도시공원" and "면적" in meas[i] and "소계" in rs[2][i]:
            rec.setdefault("도시공원_천㎡", v)
    out.append(rec)
ps = pd.DataFrame(out)
for c in ps.columns[1:]:
    ps[c] = pd.to_numeric(ps[c], errors="coerce")
ps["기준연도"] = 2024
ps.to_sql("park_stat", con, index=False)
print(f"park_stat  {len(ps)} rows")

# ----------------------------------------------------------------- station
st = pd.read_excel(found["station"][0])
a = st["역사도로명주소"].astype(str)
st = st[a.str.startswith(("서울특별시", "서울시"))].copy()   # BOTH spellings occur
st["자치구명"] = st["역사도로명주소"].astype(str).str.split().str[1]
st = st.rename(columns={"역사명": "역명", "역위도": "위도", "역경도": "경도"})
st[["역번호", "역명", "노선명", "환승역구분", "운영기관명", "자치구명",
    "역사도로명주소", "위도", "경도", "데이터기준일자"]].to_sql("station", con, index=False)
print(f"station    {len(st)} rows")

# ----------------------------------------------------------------- population
# KOSIS DT_201003_A010006 "등록인구(연령별/동별)", extracted at 자치구 level.
# One header row, then seven label columns before the periods:
#   0 구코드 | 1 자치구명 | 2 연령코드 | 3 연령대 | 4 항목코드 | 5 인구구분 | 6 단위
# The file carries annual 2014-2025 AND two 2026 quarters. Only the annual
# columns are kept, so 연도 is an integer and lines up with crime.연도. Mixing
# years and quarters in one column would make any filter on it ambiguous.
rs = list(csv.reader(io.StringIO(read_text(found["population"][0]))))
periods = [re.sub(r"\s*년$", "", c).strip() for c in rs[0]]   # "2014 년" -> "2014"
out, skipped = [], set()
for r in rs[1:]:
    if len(r) < 8 or not r[1].strip():
        continue
    gu = r[1].strip()
    if gu == "합계":                      # Seoul total; leaving it in doubles every sum
        continue
    band, kind = r[3].strip(), r[5].strip()
    for i in range(7, len(r)):
        p = periods[i]
        if not re.fullmatch(r"\d{4}", p):          # the 2026.1/4, 2026.2/4 columns
            if p:
                skipped.add(p)
            continue
        # blank or '-' is a genuine zero, not a missing value: with those cells
        # absent the age bands still sum exactly to 합계 in every district-year.
        # Loading them as 0 keeps the grid complete, so a question about a band
        # that really is empty returns 0 instead of no rows at all.
        v = r[i].strip()
        out.append([gu, int(p), kind, band, 0 if v in ("", "-") else int(v)])
pd.DataFrame(out, columns=["자치구명", "연도", "인구구분", "연령대", "인구수"]) \
  .to_sql("population", con, index=False)
yrs = {r[1] for r in out}
print(f"population {len(out):,} rows, {min(yrs)}-{max(yrs)}"
      + (f"   (not loaded: {', '.join(sorted(skipped))})" if skipped else ""))

# ----------------------------------------------------------------- crime
rs = list(csv.reader(io.StringIO(read_text(found["crime"][0]))))
years = [c.split()[0][1:] if c.startswith("Y") else "" for c in rs[0]]
types = [re.sub(r"^\d+ ", "", c) for c in rs[2]]
meas = [re.sub(r"^T\d+ ", "", c) for c in rs[3]]
out = []
for r in rs[4:]:
    gu = re.sub(r"^\d+ ", "", r[1]).strip()
    if gu == "소계":                      # Seoul total row
        continue
    rec = {}
    for i in range(2, len(r)):
        y = years[i]
        if y in ("2011", "2012", "2013"):   # no district-level data in those years
            continue
        v = r[i].strip()
        # an isolated '-' means zero occurrences, not missing
        rec.setdefault((y, types[i]), {})[meas[i]] = 0 if v == "-" else int(v)
    for (y, t), d in rec.items():
        out.append([gu, int(y), t, d.get("발생"), d.get("검거")])
out.sort(key=lambda x: (x[1], x[0], x[2]))
pd.DataFrame(out, columns=["자치구명", "연도", "범죄유형", "발생건수", "검거건수"]) \
  .to_sql("crime", con, index=False)
print(f"crime      {len(out):,} rows")

# -------------------------------------------------------- rent, de-duplicated
# The 2025 file holds 447,647 rows that repeat another row on every identifying
# field. rent is the table every query uses; rent_raw keeps the published rows
# so the duplicate analysis stays reproducible.
#
# A table and not a view. A view would re-run this GROUP BY on every access,
# which costs about 6 seconds for a row count and 14 for a GROUP BY — a fifth of
# the five-minute budget if the agent makes ten calls.
print("\nrent, de-duplicated")
con.execute("""
CREATE TABLE rent AS
    SELECT * FROM rent_raw WHERE 접수년도 <> 2025
    UNION ALL
    SELECT 접수년도, 자치구코드, 자치구명, 법정동코드, 법정동명, 지번구분코드,
           지번구분, 본번, 부번, 층, 계약일, 전월세구분, 임대면적,
           "보증금(만원)", "임대료(만원)", 건물명, 건축년도, 건물용도,
           계약기간, 신규계약구분, 갱신청구권사용, 종전보증금, 종전임대료
    FROM rent_raw WHERE 접수년도 = 2025
    GROUP BY 자치구명, 법정동명, 본번, 부번, 층, 계약일, 전월세구분, 임대면적,
             "보증금(만원)", "임대료(만원)", 건물명, 건축년도, 건물용도, 계약기간""")
print(f"  {con.execute('SELECT count(*) FROM rent').fetchone()[0]:,} rows")

# ----------------------------------------------------------------- indexes
# Only the six tables the agent sees. rent_raw is read twice in the whole
# project, so an index on it would cost build time for nothing.
for t in ("rent", "park", "park_stat", "station", "population", "crime"):
    con.execute(f"CREATE INDEX IF NOT EXISTS i_{t}_gu ON {t}(자치구명)")
con.execute("CREATE INDEX IF NOT EXISTS i_rent_year ON rent(접수년도)")
con.execute("CREATE INDEX IF NOT EXISTS i_rent_use  ON rent(건물용도)")
con.execute("CREATE INDEX IF NOT EXISTS i_pop_year  ON population(연도)")
con.execute("CREATE INDEX IF NOT EXISTS i_crime_year ON crime(연도)")
con.commit()

# ----------------------------------------------------------------- checks
print("\nChecks")
q = lambda s: con.execute(s).fetchone()[0]
TABLES = ("rent", "park", "park_stat", "station", "population", "crime")
sets = {t: {r[0] for r in
            con.execute(f"SELECT DISTINCT 자치구명 FROM {t} WHERE 자치구명 IS NOT NULL")}
        for t in TABLES}
base = sets["park"]
print("  district names identical in all six tables:",
      all(s == base for s in sets.values()), f"({len(base)} districts)")
# five rows in the 2025 rent file have no district at all
for t in TABLES:
    n = q(f"SELECT count(*) FROM {t} WHERE 자치구명 IS NULL")
    if n:
        print(f"  WARNING: {t} has {n} rows with no 자치구명")
for y, expected in ((2014, 10_369_593), (2025, 9_579_177)):
    n = q(f"""SELECT sum(인구수) FROM population
              WHERE 인구구분='계' AND 연도={y} AND 연령대='합계'""")
    print(f"  population {y}:   {n:,}  (expected {expected:,})")
# population and crime must cover the same years for any per-resident trend
py = {r[0] for r in con.execute("SELECT DISTINCT 연도 FROM population")}
cy = {r[0] for r in con.execute("SELECT DISTINCT 연도 FROM crime")}
print(f"  years in both population and crime: {min(py & cy)}-{max(py & cy)}"
      f"   population only: {sorted(py - cy) or 'none'}"
      f"   crime only: {sorted(cy - py) or 'none'}")
area = q("SELECT round(sum(면적_천㎡),1) FROM park_stat")
print(f"  park area total:  {area:,}  (published 173,146.3 incl. 서울대공원 6,670)")
print(f"  rent: {q('SELECT count(*) FROM rent'):,} rows"
      f"   rent_raw, as published: {q('SELECT count(*) FROM rent_raw'):,}")
con.close()
print("\nWritten:", DB_PATH)
