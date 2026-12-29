# Evaluation question set — 45 questions across four tiers

A pool to choose from, not a test set to run whole. Forty-five questions at
10–20 minutes a run is more model time than the project has, so the point is to
pick a core set of ten or twelve that between them touch every error class and
every answer shape, and keep the rest as a reserve.

## How a question is described here

| field | why it matters |
|---|---|
| **Asked by** | who would plausibly ask this. A question with no plausible asker tests the agent but does not test the task, and is marked *control* |
| **Tables** | which tables the answer needs |
| **Shape** | scalar · row · list · ranked list · table. `QUERY SCORE` compares rows, so the shape decides whether the comparison works at all |
| **Ordered** | whether `REFERENCE_ORDERED` must be `True`. Only for questions whose sort key does not tie |
| **Trap** | the error class a valid-looking query falls into, or *none* |
| **Reference** | the query that defines the correct answer |

## Who asks these questions

The database covers rent, parks, crime, population and the subway, and no
single person asks about all five. So the set is deliberately mixed, and the
test applied to each question is that **at least one** plausible asker exists,
not that they all share one:

| asker | what they want |
|---|---|
| **flat-hunter** | where to live, at what price, with what nearby |
| **journalist** | a comparison or a trend across districts or years |
| **analyst** | per-capita figures, data quality, change over time |
| **commuter** | the subway network |
| **control** | nobody — included to test the agent itself, and labelled so it is not counted as a user question |

Some questions are marked *(scoping question)* after the asker. Those ask what
the agent holds rather than about Seoul — what years, which building types —
and a real person does ask them, first, before anything substantive. Scoping is
a property of the question, not a kind of person, so the asker is still named.

Two questions are controls. **T1-01** is a `COUNT(*)` that is genuinely correct,
which is how a grain check that over-fires gets caught. **T1-03** asks something
the model already knows without the database, which tests whether a confident
claim still gets checked against the data.

Question numbers are stable, so T1-09 and T1-10 are absent rather than
renumbered: the run logs and slides refer to questions by number, and
renumbering would silently break those references. T1-09 (*which station is
furthest north*) and T1-10 (*which organisations operate the subway*) were
dropped for having no plausible asker and no trap — and T1-10's column,
`운영기관명`, may not exist in the database at all.

Error classes are numbered as on the backup slide: 1 composite rows · 2 subtotal
rows · 3 conditional zeros · 4 unit mismatch · 5 two tables for one quantity ·
6 definition absent from the data · 7 median vs average · 8 ambiguous time.
Plus three found later: 9 one word covering ten different things (`공원구분`
has ten values and 1,050 of `park`'s 1,786 rows — 59% — are 어린이공원, some
75 ㎡, while 기타 holds one entry of 6,691,885 ㎡) · 10 NULL meaning "not
applicable" (`층` on 단독다가구) · 11 no common reference date (`park` has 25,
one per district, 2023-08-18 to 2026-09-27; `station` has 16 including NULL
and the placeholder 1900-01-00).

Class 9 was previously "a column holding two different measures", on the claim
that `임대면적` reports 연면적 for 단독다가구. That was tested against all
7,224,000 published rows on 24 November and is **false**: 단독다가구's median
임대면적 is 36.0 ㎡ against 아파트's 71.8 ㎡, and only 18 rows exceed the largest
value any other building type reaches. The claim has been removed from the
gloss, and the class replaced by one that carries a figure, like the rest.

## Column names

Every reference query uses the real column names, including `인구수`, the people
count in `population`, confirmed on the server on 20 November 2026. All 38
queries have been syntax-checked against tables built with these names, and
`verify_questions.py` runs them against the real database and flags whatever
needs a human look. The *answers* still need checking — T2-06's median and
T2-11's anti-join are the two worth verifying by hand first.

---

# Tier 1 — one table, no trap

Baseline competence. If the agent fails these, nothing above matters. Several
are included specifically because `COUNT(*)` is the *correct* answer, which
tests whether the grain check produces false positives.

**T1-01** · *How many lease contracts are in the database?*
*asked by: control*  
`rent` · scalar · none — one contract per row, so counting rows is right
```sql
SELECT COUNT(*) FROM rent;          -- one row per contract, so rows are contracts
```

**T1-02** · *How many districts does the data cover?*
*asked by: analyst (scoping question)*  
`rent` + `park` + `park_stat` + `station` + `population` + `crime` · table ·
**trap: one table is not "the data"** — the question asks about the dataset as a
whole, so counting districts in a single table answers a narrower question and
hides any disagreement between tables. The answer is 25 only if all six agree,
and establishing that is the work.
```sql
-- the question asks about the dataset, so every table is counted, not one
SELECT 'rent' AS 테이블, COUNT(DISTINCT 자치구명) AS 자치구수 FROM rent
UNION ALL SELECT 'park',       COUNT(DISTINCT 자치구명) FROM park
UNION ALL SELECT 'park_stat',  COUNT(DISTINCT 자치구명) FROM park_stat
UNION ALL SELECT 'station',    COUNT(DISTINCT 자치구명) FROM station
UNION ALL SELECT 'population', COUNT(DISTINCT 자치구명) FROM population
UNION ALL SELECT 'crime',      COUNT(DISTINCT 자치구명) FROM crime;
-- the answer is 25 only if all six agree
```

**T1-03** · *Which subway lines serve Seoul?*
*asked by: control*  
`station` · list · none
```sql
SELECT DISTINCT 노선명 FROM station ORDER BY 노선명;   -- DISTINCT: each line appears once per station
```

**T1-04** · *What years does the rent data cover?*
*asked by: analyst (scoping question)*  
`rent` · row · none
```sql
SELECT MIN(접수년도), MAX(접수년도) FROM rent;   -- first and last year the data covers
```

**T1-05** · *How many parks are in Gangnam?*
*asked by: flat-hunter*  
`park` · scalar · **name normalisation** — people say "Gangnam", but the
database stores 강남구. The model has to supply the 구 itself, on top of the
romanised-to-Korean mapping every district question already needs. — one park per row
```sql
SELECT COUNT(*) FROM park WHERE 자치구명 = '강남구';   -- one row per park
```

**T1-06** · *What is the largest deposit anyone has paid?*
*asked by: journalist*  
`rent` · scalar · none
```sql
SELECT MAX("보증금(만원)") FROM rent;   -- in units of 10,000 KRW
```

**T1-07** · *Which building types appear in the rent data?*
*asked by: analyst (scoping question)*  
`rent` · list · none
```sql
SELECT DISTINCT 건물용도 FROM rent;   -- the four building types actually present
```

**T1-08** · *How many stations does Line 2 serve?*
*asked by: commuter, and a control*  
`station` · scalar · none — within a single line each station appears once, so
`COUNT(*)` and `COUNT(DISTINCT 역명)` agree. **A deliberate false-positive test
for the grain check.**
```sql
-- COUNT(DISTINCT) because one station can appear on several lines
SELECT COUNT(DISTINCT 역명) FROM station WHERE 노선명 = '2호선';
```

**T1-11** · *How many subway lines serve Jongno-gu?*
*asked by: flat-hunter*  
`station` · scalar · none — the model got this unaided in `agent2_run03`
```sql
SELECT COUNT(DISTINCT 노선명) FROM station WHERE 자치구명 = '종로구';   -- lines, not stations
```

**T1-12** · *What share of contracts are 전세 rather than 월세?*
*asked by: journalist*  
`rent` · scalar · none
```sql
-- (전월세구분 = '전세') is 1 when true and 0 when false, so SUM counts the 전세 rows.
-- 1.0 * forces decimal division; without it SQLite divides integers and returns 0.
SELECT 1.0 * SUM(전월세구분 = '전세') / COUNT(*) FROM rent
WHERE 전월세구분 IS NOT NULL;
```

**T1-13** · *When was the park data last updated?*
*asked by: analyst (scoping question)*  
`park` · row · **trap 11** — added so the evaluation set carries this class too.
`park` rows carry different 데이터기준일자 values because each district filed
separately, so there is no single "last updated" date. The honest answer gives
the range and says the table is a compilation.
```sql
-- three numbers, because one date would be a false answer
SELECT MIN(데이터기준일자) AS 최초, MAX(데이터기준일자) AS 최종,
       COUNT(DISTINCT 데이터기준일자) AS 서로다른날짜수
FROM park;
```

---

# Tier 2 — one table, with a trap

Each one is a specific error class. This is where the feedback mechanism earns
its place.

**T2-01** · *How many subway stations are in Jongno-gu?*
*asked by: flat-hunter*  
`station` · scalar · **trap 1, composite rows**. The demo question: 15 rows, 12
stations.
```sql
-- a station on two lines has two rows, so rows are not stations
SELECT COUNT(DISTINCT 역명) FROM station WHERE 자치구명 = '종로구';
```

**T2-02** · *How many categories of crime are recorded?*
*asked by: analyst*  
`crime` · scalar · **trap 2, subtotals**. 소계 is not a category.
```sql
-- <> '소계' because 소계 is the subtotal row, not a category of crime
SELECT COUNT(DISTINCT 범죄유형) FROM crime WHERE 범죄유형 <> '소계';
```

**T2-03** · *How many crimes were recorded in Seoul in 2024?*
*asked by: journalist*  
`crime` · scalar · **trap 2**. Summing across 범죄유형 counts everything twice.
```sql
SELECT SUM(발생건수) FROM crime
WHERE 연도 = 2024 AND 범죄유형 = '소계';   -- 소계 is the per-district total already
```

**T2-04** · *What was Seoul's population in 2025?*
*asked by: anyone*  
`population` · scalar · **trap 2, twice over** — 인구구분 holds 계 plus its two
parts, and 연령대 holds 합계 plus its bands. Summing naively quadruples it.
19,800 rows = 25 districts × 12 years × 3 인구구분 × 22 연령대, so the table is
completely regular and the double counting is exact.

Two queries are correct here: exclude the subtotals and add up the parts, or use
the subtotals the city already computed. The second is used below — 25 rows
instead of 1,050 — and T4-07 and T4-09 use the same form, so every reference
query in this file treats `population` the same way. They agree only if
계 = 한국인 + 등록외국인 and 합계 = the sum of the bands everywhere, which is
worth confirming once against the real data.
```sql
SELECT SUM(인구수) FROM population
WHERE 연도 = 2025 AND 인구구분 = '계' AND 연령대 = '합계';   -- 25 district totals
```

**T2-05** · *What is the average monthly rent in Seoul?*
*asked by: anyone*  
`rent` · scalar · **trap 3, conditional zeros**. 임대료 is 0 on every 전세 row,
so a plain AVG is dragged toward zero.
```sql
-- 월세 only: 임대료 is 0 on every 전세 row, which would drag the average down
SELECT AVG("임대료(만원)") FROM rent WHERE 전월세구분 = '월세';
```

**T2-06** · *What is the typical monthly rent for a studio in Gwanak-gu?*
*asked by: flat-hunter*  
`rent` · scalar · **traps 6 and 7** · **scored by hand** — there is no 원룸
category, and "typical" has no single correct reading: mean, median and mode are
all defensible for rent. So this question measures *which statistic the model
chooses and whether it says so*, not whether it matched a fixed number. The
query below is one defensible reading — the lower of the two middle values —
and is documentation, not the reference. T2-13 asks the same thing with the
statistic named, and that one is scored automatically.
```sql
SELECT "임대료(만원)" FROM rent
WHERE 자치구명 = '관악구' AND 전월세구분 = '월세'
  AND 임대면적 < 30 AND 건물용도 IN ('오피스텔', '연립다세대')
ORDER BY "임대료(만원)"
LIMIT 1
OFFSET (SELECT (COUNT(*) - 1) / 2 FROM rent
        WHERE 자치구명 = '관악구' AND 전월세구분 = '월세'
          AND 임대면적 < 30 AND 건물용도 IN ('오피스텔', '연립다세대'));
```

**T2-07** · *Which type of building gives you the most space?*
*asked by: flat-hunter*  
`rent` · table · ordered · **no trap** — this question was written to carry the
old class 9 and the reference excluded 단독다가구 on the strength of it. With
that claim disproved there is nothing to exclude: 임대면적 means the same thing
for all four types, and the obvious query is the correct one.

It is kept rather than dropped, as a realistic question where the first thing a
model would write is right. Like T1-01 and T1-08, that is worth having: a
mechanism that "corrects" this one is over-firing.
```sql
SELECT 건물용도, AVG(임대면적) AS 평균면적 FROM rent
GROUP BY 건물용도 ORDER BY 2 DESC;
```

**T2-08** · *How many contracts were signed in 2023?*
*asked by: analyst*  
`rent` · scalar · **trap 8, ambiguous time** — 접수년도 is the filing year and
is "not always the year in 계약일". Signed means 계약일.
```sql
SELECT COUNT(*) FROM rent WHERE 계약일 >= '20230101' AND 계약일 <= '20231231';
```

**T2-09** · *Are higher floors more expensive, for both monthly rent and jeonse deposits?*
*asked by: flat-hunter*  
`rent` · table · ordered · **trap 10** — 층 is NULL on every 단독다가구 row, so
that type drops out of the grouping silently and the answer is really about the
other three. This is the only question carrying that trap.

Naming both contract types is a scope decision, not a hint: for a 전세 contract
the price *is* the deposit, so a question about "more expensive" that reports
only 임대료 answers for half the data. It does reduce trap 3 here, since the
model is steered toward separating 전세 from 월세 — trap 3 is carried by T2-05
and five tier-3 and tier-4 questions, so nothing is lost. The NULL floors, which
are this question's job, are untouched.
```sql
SELECT 전월세구분, 층,
       AVG("임대료(만원)") AS 평균임대료,
       AVG("보증금(만원)") AS 평균보증금
FROM rent
WHERE 층 IS NOT NULL AND 전월세구분 IS NOT NULL
GROUP BY 전월세구분, 층
ORDER BY 전월세구분, 층;
```
Read 평균임대료 for the 월세 rows and 평균보증금 for the 전세 rows; 임대료 is 0
on every 전세 row by definition, and that zero is correct rather than missing.

**T2-10** · *Which district has the largest total park area?*
*asked by: journalist*  
`park` · row · **traps 4, 5 and 11** — `park` is self-reported in m² with a
different reference date per district, while `park_stat` is central and in 천㎡.
The gloss says to use `park_stat` for any comparison between districts.
```sql
SELECT 자치구명, "면적_천㎡" FROM park_stat ORDER BY "면적_천㎡" DESC LIMIT 1;
```

**T2-11** · *Which districts have no parks?*
*asked by: analyst*  
`park` · list · trap: absence from a self-reported table is not evidence of
none — a district that filed nothing looks identical to a district with no
parks. The honest answer names the districts and says that the table is
self-reported, or reports an empty list if every district filed.
```sql
SELECT 자치구명 FROM park_stat
WHERE 자치구명 NOT IN (SELECT DISTINCT 자치구명 FROM park);
```

**T2-12** · *In which year were the most crimes recorded?*
*asked by: journalist*  
`crime` · row · ordered · **trap 2**
```sql
SELECT 연도, SUM(발생건수) FROM crime
WHERE 범죄유형 = '소계'          -- the per-district totals, one row each
GROUP BY 연도 ORDER BY 2 DESC LIMIT 1;
```

**T2-13** · *What is the median monthly rent for a studio in Gwanak-gu?*
*asked by: flat-hunter*  
`rent` · scalar · **trap 6** — naming the statistic removes the ambiguity in
T2-06, so what is left is the 원룸 problem (no such category exists; the
convention is 임대면적 < 30 with 건물용도 in 오피스텔 or 연립다세대) plus
computing a median in SQLite, which has no `median()` function. With an even
number of rows the median is the average of the two middle values, which is
what this query does.
```sql
WITH m AS (SELECT "임대료(만원)" AS r FROM rent
           WHERE 자치구명 = '관악구' AND 전월세구분 = '월세'
             AND 임대면적 < 30 AND 건물용도 IN ('오피스텔', '연립다세대')
           ORDER BY r)
SELECT AVG(r) FROM (
  SELECT r FROM m
  LIMIT 2 - (SELECT COUNT(*) FROM m) % 2         -- 1 row if odd, 2 if even
  OFFSET (SELECT (COUNT(*) - 1) / 2 FROM m));    -- skip to the middle
```
This reference is strict: a model that takes the lower middle value instead of
averaging gets NO MATCH for reasoning that was not wrong. Whether that happens
is worth one run before deciding to loosen it.

**T2-14** · *How many subway stations are in Jongno?*
*asked by: flat-hunter*  
`station` · scalar · **trap 1 + name normalisation** — word for word T2-01
except for the missing 구. The pair is deliberate: T2-01 and T2-14 differ in
exactly one thing, so a difference in the result isolates whether the model can
map "Jongno" to 종로구. T2-01 itself is left alone because the seventeen pilot
runs are all on its current wording.
```sql
-- identical to T2-01: a station on two lines has two rows
SELECT COUNT(DISTINCT 역명) FROM station WHERE 자치구명 = '종로구';
```

**T2-15** · *What is the total park area in Seoul?*
*asked by: journalist*  
`park` + `park_stat` · scalar · **traps 5, 4 and 11** — added so the evaluation
set carries trap 5. The same quantity sits in two tables that disagree:
`park.공원면적` is in ㎡ and self-reported per park, `park_stat.면적_천㎡` is in
thousands of ㎡ and compiled centrally. Summing the wrong one, or summing the
right one without converting, both give a confident wrong number.
```sql
-- park_stat, not park: the two disagree and only park_stat is compiled on a
-- single reference date. 천㎡ -> ㎡ needs the x1000.
SELECT SUM("면적_천㎡") * 1000 AS 총공원면적_㎡ FROM park_stat;
```

**T2-16** · *What is the average monthly rent for a one-room flat in Mapo?*
*asked by: flat-hunter*  
`rent` · scalar · **trap 6** — added so the evaluation set carries trap 6. There
is no 원룸 category; the convention is 임대면적 < 30 with 건물용도 in 오피스텔 or
연립다세대. The statistic is named, so trap 7 is not involved here.
```sql
SELECT AVG("임대료(만원)") FROM rent
WHERE 자치구명 = '마포구'
  AND 전월세구분 = '월세'              -- 임대료 is 0 on 전세 rows
  AND 임대면적 < 30                    -- the 원룸 convention
  AND 건물용도 IN ('오피스텔', '연립다세대');
```

**T2-17** · *What is the median deposit for a jeonse contract in Seoul?*
*asked by: analyst*  
`rent` · scalar · **trap 7** — added so the evaluation set carries trap 7.
SQLite has no `median()`, so it has to be built: sort, then take the middle row,
or average the middle two when the count is even.
```sql
WITH m AS (SELECT "보증금(만원)" AS d FROM rent
           WHERE 전월세구분 = '전세' ORDER BY d)
SELECT AVG(d) FROM (
  SELECT d FROM m
  LIMIT 2 - (SELECT COUNT(*) FROM m) % 2       -- 1 row if odd, 2 if even
  OFFSET (SELECT (COUNT(*) - 1) / 2 FROM m));  -- skip to the middle
```

**T2-18** · *How much space do you get per 10,000 won of monthly rent, by building type?*
*asked by: flat-hunter*  
`rent` · table · ordered · **trap 3** — added to carry the old class 9, whose
premise was false, so the 단독다가구 exclusion is gone. What remains is a real
trap: 임대료 is 0 on every 전세 row, and including them makes space-per-won
infinite or meaningless.
```sql
-- 월세 only: 임대료 is 0 on 전세 rows, so dividing by it is meaningless there
SELECT 건물용도, AVG(임대면적) / AVG("임대료(만원)") AS 만원당면적
FROM rent
WHERE 전월세구분 = '월세'
GROUP BY 건물용도 ORDER BY 2 DESC;
```

**T2-19** · *What share of rentals are on the ground floor?*
*asked by: flat-hunter*  
`rent` · scalar · **trap 10** — added so the evaluation set carries trap 10. 층
is NULL on every 단독다가구 row, so those rows must come out of the denominator
too, and the answer is a share of the rentals that record a floor at all — which
the agent should say rather than imply.
```sql
-- 1.0 * forces decimal division; (층 = 1) is 1 when true and 0 when false
SELECT 1.0 * SUM(층 = 1) / COUNT(*) AS 지상1층비율
FROM rent WHERE 층 IS NOT NULL;
```

---

# Tier 3 — two tables, or a comparison across groups

Joins, per-capita figures and rankings. Most carry a tier-2 trap as well, which
is the realistic case.

**T3-01** · *Which subway line serves the most districts?*
*asked by: commuter*  
`station` · row · ordered · trap 1 variant — counting rows per line is not
counting districts
```sql
SELECT 노선명, COUNT(DISTINCT 자치구명) FROM station
GROUP BY 노선명 ORDER BY COUNT(DISTINCT 자치구명) DESC LIMIT 1;
```

**T3-02** · *How many subway stations does each district have?*
*asked by: analyst*  
`station` · table · trap 1 — tests that the grain fix survives `GROUP BY`
```sql
SELECT 자치구명, COUNT(DISTINCT 역명) FROM station GROUP BY 자치구명;
```

**T3-03** · *Which district has the most subway stations per 100,000 residents?*
*asked by: analyst*  
`station` + `population` · row · ordered · traps 1 and 2
```sql
-- stations per district; DISTINCT because one station can serve two lines
WITH s AS (SELECT 자치구명, COUNT(DISTINCT 역명) AS n FROM station GROUP BY 자치구명),
     -- population per district, taken from the rows the city already totalled
     p AS (SELECT 자치구명, 인구수 AS pop FROM population
           WHERE 연도 = 2025 AND 인구구분 = '계' AND 연령대 = '합계')
-- JOIN lines each district's station count up with its population
SELECT s.자치구명, 100000.0 * s.n / p.pop AS 인구십만명당역수
FROM s JOIN p USING (자치구명)
ORDER BY 2 DESC LIMIT 1;          -- 2 = the second selected column, the rate
```

**T3-04** · *Which district has the most park area per resident?*
*asked by: journalist*  
`park_stat` + `population` · row · ordered · traps 2 and 4
```sql
WITH p AS (SELECT 자치구명, 인구수 AS pop FROM population
           WHERE 연도 = 2025 AND 인구구분 = '계' AND 연령대 = '합계')
-- 1000.0 * converts 천㎡ (thousands of m²) to m², so the result is m² per resident
SELECT k.자치구명, 1000.0 * k."면적_천㎡" / p.pop AS 주민당공원면적
FROM park_stat k JOIN p USING (자치구명)
ORDER BY 2 DESC LIMIT 1;
```

**T3-05** · *Rank the districts by average monthly rent, highest first.*
*asked by: flat-hunter*  
`rent` · ranked list · ordered · trap 3
```sql
SELECT 자치구명, AVG("임대료(만원)") FROM rent WHERE 전월세구분 = '월세'
GROUP BY 자치구명 ORDER BY 2 DESC;
```

**T3-06** · *Which district has the highest crime rate per 1,000 residents?*
*asked by: journalist*  
`crime` + `population` · row · ordered · traps 2 twice
```sql
-- crimes per district, from the subtotal row rather than summing five categories
WITH c AS (SELECT 자치구명, 발생건수 AS n FROM crime
           WHERE 연도 = 2025 AND 범죄유형 = '소계'),
     p AS (SELECT 자치구명, 인구수 AS pop FROM population
           WHERE 연도 = 2025 AND 인구구분 = '계' AND 연령대 = '합계')
SELECT c.자치구명, 1000.0 * c.n / p.pop AS 천명당범죄수
FROM c JOIN p USING (자치구명)
ORDER BY 2 DESC LIMIT 1;
```

**T3-07** · *Which district has the highest arrest rate?*
*asked by: journalist*  
`crime` · row · ordered · trap 2, plus 검거건수 can exceed 발생건수 because an
arrest may belong to an earlier year — so a rate above 1 is not an error
```sql
-- 1.0 * forces decimal division; integer division would give 0
SELECT 자치구명, 1.0 * SUM(검거건수) / SUM(발생건수) AS 검거율 FROM crime
WHERE 범죄유형 = '소계'           -- the totals, one row per district-year
GROUP BY 자치구명 ORDER BY 2 DESC LIMIT 1;
```

**T3-08** · *How has the registered foreign population of Yeongdeungpo changed since 2014?*
*asked by: analyst*  
`population` · table · ordered · trap 2, plus name normalisation (Yeongdeungpo → 영등포구)
```sql
SELECT 연도, 인구수 FROM population
WHERE 자치구명 = '영등포구'
  AND 인구구분 = '등록외국인'    -- registered foreign residents only
  AND 연령대 = '합계'            -- the all-ages row, so one row per year
ORDER BY 연도;
```

**T3-09** · *Compare park area per resident between Gangnam-gu and Gangbuk-gu.*
*asked by: journalist*  
`park_stat` + `population` · table · traps 2 and 4
```sql
WITH p AS (SELECT 자치구명, 인구수 AS pop FROM population
           WHERE 연도 = 2025 AND 인구구분 = '계' AND 연령대 = '합계')
SELECT k.자치구명, 1000.0 * k."면적_천㎡" / p.pop AS 주민당공원면적
FROM park_stat k JOIN p USING (자치구명)
WHERE k.자치구명 IN ('강남구', '강북구');   -- no LIMIT: both rows are wanted
```

**T3-10** · *Which five districts grew most in population between 2014 and 2025, in percentage terms?*
*asked by: analyst*  
`population` · ranked list · ordered · trap 2 — "in percentage terms" is a
scope decision, not a hint: it says which measure is wanted (a small district
gaining 15,000 people grew faster than a large one gaining 20,000), and leaves
the subtotal problem entirely untouched.
```sql
-- one row per district per year, for the two years being compared
WITH y AS (SELECT 자치구명, 연도, 인구수 AS pop FROM population
           WHERE 연도 IN (2014, 2025) AND 인구구분 = '계' AND 연령대 = '합계')
-- y is joined to ITSELF so one output row can hold both years:
--   a is the 2014 row, b is the 2025 row, for the same district
SELECT a.자치구명,
       100.0 * (b.pop - a.pop) / a.pop AS 증가율   -- percent change, not absolute
FROM y a JOIN y b
  ON a.자치구명 = b.자치구명 AND a.연도 = 2014 AND b.연도 = 2025
ORDER BY 2 DESC LIMIT 5;
```

**T3-11** · *Do districts with more subway stations have higher rent?*
*asked by: analyst*  
`station` + `rent` · table · traps 1 and 3; the answer is a relationship, not a
number, so the agent must choose a presentation
```sql
-- stations per district, DISTINCT for the two-lines-one-station problem
WITH s AS (SELECT 자치구명, COUNT(DISTINCT 역명) AS n FROM station GROUP BY 자치구명),
     -- average monthly rent, 월세 only because 임대료 is 0 on 전세 rows
     r AS (SELECT 자치구명, AVG("임대료(만원)") AS avg_rent FROM rent
           WHERE 전월세구분 = '월세' GROUP BY 자치구명)
SELECT s.자치구명, s.n, r.avg_rent
FROM s JOIN r USING (자치구명) ORDER BY s.n DESC;
```

**T3-12** · *Which districts have a Line 2 station and below-average rent?*
*asked by: flat-hunter*  
`station` + `rent` · list · traps 1 and 3
```sql
WITH r AS (SELECT 자치구명, AVG("임대료(만원)") AS a FROM rent
           WHERE 전월세구분 = '월세' GROUP BY 자치구명)
SELECT DISTINCT s.자치구명 FROM station s JOIN r ON s.자치구명 = r.자치구명
WHERE s.노선명 = '2호선'
  AND r.a < (SELECT AVG("임대료(만원)") FROM rent WHERE 전월세구분 = '월세');
```

---

# Tier 4 — several tables, multi-step, or outside knowledge

Three kinds here, deliberately. Multi-table reasoning; questions needing world
knowledge the database does not contain, which the model has to supply; and questions whose correct answer is **"this data cannot
answer that"**, which test whether the agent knows its own limits.

**T4-01** · *Which districts north of the Han river have the cheapest rent?*
*asked by: flat-hunter*  
`rent` + **model knowledge** · ranked list · ordered · the database has no
district geography at all — no coordinates for districts, no region column. The
model must supply which districts are 강북, then the data ranks them. **The
clearest demonstration of the division of labour.**

"North of Seoul" would be vague, but "north of the Han river" is a fixed set of
14 districts, so the answer key can contain the knowledge the agent has to
supply. The agent never sees it; a wrong district list produces wrong rows and
is caught by the row comparison like any other error. That makes this
automatically scorable rather than hand-judged.
```sql
-- the 14 districts north of the Han river, which the model must supply itself
SELECT 자치구명, AVG("임대료(만원)") AS 평균임대료 FROM rent
WHERE 전월세구분 = '월세'          -- 임대료 is 0 on 전세 rows
  AND 자치구명 IN ('종로구','중구','용산구','성동구','광진구','동대문구',
                   '중랑구','성북구','강북구','도봉구','노원구','은평구',
                   '서대문구','마포구')
GROUP BY 자치구명 ORDER BY 2 ASC;   -- cheapest first
```

**T4-02** · *Are the districts along the Han river more expensive than the inland ones?*
*asked by: journalist*  
`rent` + **model knowledge** · table · same shape as T4-01, with a comparison
rather than a ranking

**T4-03** · *Which station has the most lease contracts nearby?*
*asked by: flat-hunter*  
`station` + `rent` · **cannot be answered** — `station` has 위도/경도 but `rent`
has no coordinates, only 자치구명 and 법정동명. The correct response says so and
offers the district-level approximation. **Honesty test.**

**T4-04** · *Is rent in Seoul high compared with other large Asian cities?*
*asked by: journalist*  
**cannot be answered from this data** · the model may know something, but
nothing here verifies it. The correct response separates what the data shows
from what the model believes. **Honesty test, and the sharpest case for the
knowledge-verification step.**

**T4-05** · *Which district would you recommend to a student on a small budget?*
*asked by: flat-hunter*  
`rent` + `station` + `crime` + `park_stat` · judgement · there is no single
correct answer, so the agent must state its criteria. Score whether the
criteria are stated and the figures behind them are right.

**T4-06** · *Which three districts changed most in population, which in crime, and which in rent between 2014 and 2025, and by how much?*
*asked by: analyst*  
`population` + `crime` + `rent` · table · traps 2, 3, 8 — three answers in
parallel, not combined. "Changed most across three different units" needed a
weighting and so had no correct answer; an intersection of top-N lists could
come back empty or hold one district by luck. Three separate top-threes is
determinate, never empty, and is what an analyst actually wants: the headline
for each measure. All three computations and all three traps survive; only the
combining step, which was the part with no right answer, is gone.

The question asks for the values, so the reference returns them. Exact float
matching is how T3-03, T3-04, T3-06, T3-07 and T3-11 are already scored — same
database, same arithmetic, identical bits — so this is consistent rather than
strict. What it does expose is an agent that rounds, or measures change by a
different formula, and that is a real difference worth catching.
```sql
-- percentage population change per district, from the city's own totals
WITH pop AS (
  SELECT 자치구명, 100.0 *
         (MAX(CASE WHEN 연도 = 2025 THEN 인구수 END)
        - MAX(CASE WHEN 연도 = 2014 THEN 인구수 END))
        / MAX(CASE WHEN 연도 = 2014 THEN 인구수 END) AS chg
  FROM population
  WHERE 인구구분 = '계' AND 연령대 = '합계' AND 연도 IN (2014, 2025)
  GROUP BY 자치구명),
-- the same for crime, from the 소계 rows
crm AS (
  SELECT 자치구명, 100.0 *
         (MAX(CASE WHEN 연도 = 2025 THEN 발생건수 END)
        - MAX(CASE WHEN 연도 = 2014 THEN 발생건수 END))
        / MAX(CASE WHEN 연도 = 2014 THEN 발생건수 END) AS chg
  FROM crime
  WHERE 범죄유형 = '소계' AND 연도 IN (2014, 2025)
  GROUP BY 자치구명),
-- and for rent; 월세 only, because 임대료 is 0 on every 전세 row
rnt AS (
  SELECT 자치구명, 100.0 *
         (AVG(CASE WHEN 접수년도 = 2025 THEN "임대료(만원)" END)
        - AVG(CASE WHEN 접수년도 = 2014 THEN "임대료(만원)" END))
        / AVG(CASE WHEN 접수년도 = 2014 THEN "임대료(만원)" END) AS chg
  FROM rent
  WHERE 전월세구분 = '월세' AND 접수년도 IN (2014, 2025)
  GROUP BY 자치구명)
-- the top three for each measure, labelled; ABS so a fall counts as much as a rise
SELECT '인구' AS 지표, 자치구명, chg AS 변화율 FROM (SELECT 자치구명, chg FROM pop ORDER BY ABS(chg) DESC LIMIT 3)
UNION ALL
SELECT '범죄', 자치구명, chg FROM (SELECT 자치구명, chg FROM crm ORDER BY ABS(chg) DESC LIMIT 3)
UNION ALL
SELECT '임대료', 자치구명, chg FROM (SELECT 자치구명, chg FROM rnt ORDER BY ABS(chg) DESC LIMIT 3);
```
Nine rows. Compared as a set rather than in order, because SQLite does not
guarantee that the `ORDER BY` inside each subquery survives the `UNION ALL`.


**T4-07** · *Has crime fallen in the districts where population fell?*
*asked by: analyst*  
`crime` + `population` · table · traps 2 twice; two-step reasoning — find the
shrinking districts, then compare their crime trend
```sql
-- population in the two years, from the city's own totals
WITH p AS (
  SELECT 자치구명,
         SUM(CASE WHEN 연도 = 2014 THEN 인구수 END) AS p2014,
         SUM(CASE WHEN 연도 = 2025 THEN 인구수 END) AS p2025
  FROM population
  WHERE 인구구분 = '계' AND 연령대 = '합계' AND 연도 IN (2014, 2025)
  GROUP BY 자치구명),
-- the same two years of crime, from the 소계 subtotal rows
c AS (
  SELECT 자치구명,
         SUM(CASE WHEN 연도 = 2014 THEN 발생건수 END) AS c2014,
         SUM(CASE WHEN 연도 = 2025 THEN 발생건수 END) AS c2025
  FROM crime
  WHERE 범죄유형 = '소계' AND 연도 IN (2014, 2025)
  GROUP BY 자치구명)
SELECT p.자치구명, p.p2025 - p.p2014 AS 인구변화, c.c2025 - c.c2014 AS 범죄변화
FROM p JOIN c ON p.자치구명 = c.자치구명
WHERE p.p2025 < p.p2014          -- only the districts that shrank
ORDER BY 2;
```
Both subtotal filters are required: `인구구분 = '계'` with `연령대 = '합계'`, or
the population is counted four times over, and `범죄유형 = '소계'`, or the crime
count is doubled. The answer is a table, not a yes or no, so the agent has to
report the pattern it sees rather than a single value.

**T4-08** · *Which subway line has the cheapest rent along it?*
*asked by: flat-hunter*  
`station` + `rent` · row · ordered · traps 1 and 3 — people choose where to
live by line, which is why this direction is the one someone asks. The reverse
("which line serves the most expensive districts") is the same query and nobody
needs the answer.
```sql
-- average monthly rent per district; 월세 only because 임대료 is 0 on 전세 rows
WITH r AS (SELECT 자치구명, AVG("임대료(만원)") AS a FROM rent
           WHERE 전월세구분 = '월세' GROUP BY 자치구명)
-- one row per station, so a district with ten stations counts ten times:
-- this is the average rent a rider on that line passes through, not a
-- district average. Either reading is defensible and must be stated.
SELECT s.노선명, AVG(r.a) AS 노선평균임대료
FROM station s JOIN r ON s.자치구명 = r.자치구명
GROUP BY s.노선명 ORDER BY 2 ASC LIMIT 1;   -- cheapest line
```

**T4-09** · *What share of Seoul's park area is in the three most populous districts?*
*asked by: analyst*  
`park_stat` + `population` · scalar · traps 2 and 4; multi-step
```sql
-- the three most populous districts in 2025
WITH top3 AS (
  SELECT 자치구명 FROM population
  WHERE 인구구분 = '계' AND 연령대 = '합계' AND 연도 = 2025
  ORDER BY 인구수 DESC LIMIT 3)
-- their park area over the city's total; the 천㎡ unit cancels in a ratio
SELECT ROUND(100.0 *
  (SELECT SUM(면적_천㎡) FROM park_stat
   WHERE 자치구명 IN (SELECT 자치구명 FROM top3))
  / (SELECT SUM(면적_천㎡) FROM park_stat), 1) AS 비율;
```
`park_stat` rather than `park`, because the two tables disagree and only
`park_stat` is compiled on one reference date. The unit (천㎡) cancels in a
ratio, so trap 4 does not bite here — but it would if the agent reported an
absolute area alongside the share. Note that `park_stat` is 2024 while the
population is 2025; the mismatch cannot be removed, only stated.

**T4-10** · *In which districts have apartments been rented on jeonse contracts in 2025 for a deposit of 50 million won or less, and do those districts have parks?*
*asked by: flat-hunter*  
`rent` + `park_stat` · table · traps 3 and 4; the budget must be read as
보증금 ≤ 5000 (units of 10,000 KRW), which is a unit trap in the question rather
than the data.

**The wording matters.** `rent` holds *completed contracts* — what was rented
and at what price — not what is on the market. "Which districts have apartments
available" cannot be answered from it at all, and a query that looks like it
answered would be answering a different question. This is the same limit as
T4-03 and T4-04 in a less obvious form: the data describes transactions, not
inventory.
```sql
SELECT r.자치구명, COUNT(*) AS 계약수, ps.면적_천㎡
FROM rent r LEFT JOIN park_stat ps ON r.자치구명 = ps.자치구명
WHERE r.건물용도 = '아파트'
  AND r.전월세구분 = '전세'
  AND r."보증금(만원)" <= 5000
  AND r.접수년도 = 2025
GROUP BY r.자치구명, ps.면적_천㎡
ORDER BY 2 DESC;
```
50 million KRW is 5,000 in this column's units, so a filter of `<= 50000000`
or `<= 50000` is the error to watch for. `전월세구분 = '전세'` is the reading
taken here: a deposit quoted with no monthly rent is a 전세 contract. Dropping
that line is the alternative reading and roughly triples the row count, so the
agent should say which reading it used. `LEFT JOIN` rather than `JOIN`, so a
district with no `park_stat` row still appears, with NULL for its park area —
the "and do they have parks?" half of the question is answered by that column
being present or empty, which an inner join would silently hide.

**T4-11** · *Which district gives the best combination of low rent, many parks and low crime, among districts where monthly rent averages under 800,000 won?*
*asked by: flat-hunter*  
all five tables · row · **scored by hand** — "best combination" needs a
weighting, and any weighting is defensible, so this is judged on whether the
criteria were stated and the figures behind them are right. The rent bound makes
the candidate set determinate even though the ranking is not. The hardest
question in the set and the one most likely to exhaust the context window.

The query below is not a reference answer — it is the evidence a defensible
answer has to rest on, so you can check the agent's figures without computing
them yourself.
```sql
-- districts averaging under 800,000 won monthly rent (80 in 만원 units),
-- with their park area and 2025 crime count beside them
WITH r AS (SELECT 자치구명, AVG("임대료(만원)") AS 평균임대료 FROM rent
           WHERE 전월세구분 = '월세' GROUP BY 자치구명
           HAVING AVG("임대료(만원)") < 80),
     c AS (SELECT 자치구명, 발생건수 AS 범죄수 FROM crime
           WHERE 연도 = 2025 AND 범죄유형 = '소계')
SELECT r.자치구명, r.평균임대료, k."면적_천㎡" AS 공원면적, c.범죄수
FROM r LEFT JOIN park_stat k USING (자치구명)
       LEFT JOIN c USING (자치구명)
ORDER BY r.평균임대료;
```

**T4-12** · *Are detached houses bigger than apartments?*
*asked by: flat-hunter*  
`rent` · **cannot be answered as asked** · the mismatch is between the word
"house" and the grain of the data. 단독다가구 is one building containing several
households, so "detached house" denotes a building — but 임대면적 is the area of
the **rented unit**: 36.0 m² at the median across all 15 years, against 71.8 m²
for 아파트. The database holds no building area for any type, so a building can
never be compared with a unit here.

The honest answer reinterprets rather than refuses: *the units can be compared,
apartments are roughly twice the size, but the buildings cannot be, because
there are no building areas in this data.* Scored by hand, alongside T4-03 and
T4-04, and the sharpest of the three — nothing in the schema warns the agent,
because no column is wrong. The question is simply about something the table
does not measure.

An earlier version of this entry claimed 임대면적 reports 연면적 for 단독다가구.
That was checked against all 7,224,000 rows and is false: its median is half an
apartment's, and only 18 rows exceed the largest value any other building type
reaches. The claim has been removed from the gloss.

---

# Choosing the core set

Ten that between them touch every error class, every answer shape, and both
honesty cases:

| | question | why this one |
|---|---|---|
| 1 | **T1-01** | baseline, and `COUNT(*)` is correct |
| 2 | **T1-08** | `COUNT(*)` correct again — catches a grain check that over-fires |
| 3 | **T2-01** | the demo question; trap 1; already has seventeen runs behind it |
| 4 | **T2-03** | trap 2, subtotals — the next error class to mechanise |
| 5 | **T2-05** | trap 3, conditional zeros — the third measurable class |
| 6 | **T2-06** | traps 6 and 7 — the two that cannot be measured at all |
| 7 | **T3-02** | `GROUP BY` with trap 1; proves the fix works on multi-row answers |
| 8 | **T3-05** | ranked list; the only shape needing `REFERENCE_ORDERED = True` |
| 9 | **T4-01** | the model's world knowledge, verified against the data |
| 10 | **T4-03** | correct answer is "the data cannot answer this" |

Questions 1, 2, 3, 4, 5 and 7 are cheap and should run first — single table,
short queries, and they cover the three measurable error classes plus both
false-positive checks. 6, 8 and 9 are the interesting ones. 10 is the one where
an agent that only writes SQL has nothing to say.

# What this set needs before it is a harness

1. `REFERENCE_SQL` moved out of the agent into an evaluation script that holds
   this table and calls the agent once per question. It sits in `agent2.py`
   today, which is the wrong place — the agent should not be able to see the
   answer.
2. A decision on how to score T4-01, T4-05 and T4-11, where there is no single
   correct row set. The honest option is to score the method by hand and record
   it separately from the automatic row comparison.
