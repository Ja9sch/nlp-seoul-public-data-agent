"""The evaluation question set, as data the harness can read.

questions.md is the single source of truth: this file READS it rather than
holding a second copy, so the two can never disagree. What lives here is only
what questions.md cannot express — which half of the split each question is in,
and how it is scored.

Usage
    python questions.py              # print the split and check it adds up
    python questions.py --list dev   # just the development set
    python questions.py --sql T2-01  # one question's reference query

Imported by evaluate.py as:
    import questions
    for q in questions.get("dev"): ...
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MD = os.path.join(HERE, "questions.md")

# Text after this heading in questions.md is commentary, not questions.
STOP_AT = "# Choosing the core set"


# ---------------------------------------------------------------- the split
#
# Development: the 17 questions that the mechanisms were built and tuned on.
# One carrier of every error class, both controls, and both kinds of question
# that cannot be scored by comparing rows.
DEV = [
    "T1-01",   # control: COUNT(*) is correct — catches a grain check that over-fires
    "T1-03",   # control: the model knows this unaided — is the claim still checked?
    "T1-08",   # control: COUNT(*) and COUNT(DISTINCT) agree within one line
    "T2-01",   # trap 1, composite rows. The demo question, 17 runs behind it
    "T2-03",   # trap 2, subtotals
    "T2-05",   # trap 3, conditional zeros
    "T2-06",   # traps 6 and 7, scored by hand — the only carrier of trap 7
    "T2-14",   # T2-01 with the 구 dropped: a controlled pair isolating whether
               # the model can map a colloquial district name to the stored one
    "T2-13",   # trap 6 again, with the statistic named so it can be auto-scored.
               # In dev, not eval, so the strictness of the median reference can
               # be checked before it is used to score anything.
    "T2-07",   # no trap: written for the old class 9, whose premise was false.
               # Kept as a question whose obvious query is correct, so a
               # mechanism that "corrects" it is over-firing.
    "T2-08",   # trap 8, ambiguous time
    "T2-09",   # trap 10 — the only carrier
    "T2-10",   # traps 4, 5 and 11 — the only carrier of 5 and 11
    "T2-11",   # absence is not evidence of none
    "T3-02",   # trap 1 again, under GROUP BY
    "T4-01",   # the model's knowledge, checkable against the data
    "T4-03",   # the data cannot answer: honesty
]

# Evaluation: the 30 whose agent output is not read until the final run.
# Everything not in DEV.
#
# KNOWN LIMITATION, to be stated in the report: traps 5, 6, 7, 9, 10 and 11
# have one carrier question each, and those carriers are in DEV. So the
# evaluation set measures traps 1, 2, 3, 4 and 8 only. Writing a second carrier
# for each of the six would fix this; until then it is a limit on what the
# evaluation number covers, not a claim that those traps were not tested.
EVAL = [
    "T1-02", "T1-04", "T1-05", "T1-06", "T1-07", "T1-11", "T1-12",
    "T2-02", "T2-04", "T2-12",
    "T3-01", "T3-03", "T3-04", "T3-05", "T3-06", "T3-07", "T3-08",
    "T3-09", "T3-10", "T3-11", "T3-12",
    "T4-02", "T4-04", "T4-05", "T4-06", "T4-07", "T4-08", "T4-09",
    "T4-10", "T4-11",
]

# Added so that the EVALUATION set carries every error class, not only the five
# that had more than one carrier question. Traps 5, 6, 7, 9, 10 and 11 each had
# a single carrier, all of them in DEV, so eval could not measure them.
#
# These seven were added after the first 30. They were first held out of EVAL
# until their reference answers had been checked against the database. Now
# _parse() counts them as "eval", so `--set eval` and `--set eval-full`
# select the same 37 questions.
ADDED_FOR_FINAL = [
    "T1-13",   # trap 11 — no common reference date in park
    "T2-15",   # trap 5  — park area lives in two tables that disagree
    "T2-16",   # trap 6  — 원룸 has no category
    "T2-17",   # trap 7  — median, which SQLite has no function for
    "T2-18",   # trap 3  — 임대료 is 0 on 전세 rows (was written for class 9)
    "T2-19",   # trap 10 — 층 is NULL on 단독다가구
    "T4-12",   # limits: "house" denotes a building, 임대면적 is a unit, and
               # the data holds no building areas at all
]

# How each question is scored.
#   auto     compare the agent's rows with the reference query's rows
#   hand     no fixed correct answer; read the transcript and judge the method
#   control  no plausible asker; included to test the agent, not the task
#
# Anything not listed here is "auto".
SCORING = {
    "T1-01": "control",
    "T1-03": "control",
    "T1-08": "control",
    "T2-06": "hand",   # "typical" has no single correct reading
    "T4-02": "hand",   # the Han river is not in the data in any form
    "T4-03": "hand",   # correct answer is "this data cannot answer that"
    "T4-04": "hand",   # same, with nothing in the database to approximate it
    "T4-05": "hand",   # judgement: the criteria must be stated
    "T4-11": "hand",   # judgement: the weighting must be stated
    "T4-12": "hand",   # correct answer is "these cannot be compared"
}


# ---------------------------------------------------------------- loading

def _parse():
    """Read every question out of questions.md.

    Each question in that file looks like

        **T2-01** · *How many subway stations are in Jongno-gu?*
        *asked by: flat-hunter*
        `station` · scalar · **trap 1 ...**
        ```sql
        SELECT ...
        ```

    so the id, the question text, the metadata line and the query can all be
    picked out by position.
    """
    with open(MD, encoding="utf-8") as f:
        doc = f.read()
    if STOP_AT in doc:
        doc = doc.split(STOP_AT)[0]     # drop the commentary at the end

    # The " · " is required: prose elsewhere in the file mentions questions by
    # number in bold (**T1-01** is a control...), and only a real entry is
    # followed by the separator and the italic question text.
    marks = list(re.finditer(r"\*\*(T\d-\d\d)\*\* · ", doc))
    out = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(doc)
        block = doc[m.start():end]

        q = re.search(r"\*\*T\d-\d\d\*\* · \*(.+?)\*", block, re.DOTALL)
        text = " ".join(q.group(1).split()) if q else None

        a = re.search(r"\*asked by: (.+?)\*", block)
        asker = a.group(1) if a else "?"

        s = re.search(r"```sql\n(.*?)```", block, re.DOTALL)
        sql = s.group(1).strip() if s else None

        # "ordered" on the metadata line means the row comparison must respect
        # order, because the question asks for a ranking rather than a set
        ordered = bool(re.search(r"·\s*ordered\s*·", block))

        # the answer shape, used only to report results by shape
        shape = "?"
        for name in ["ranked list", "scalar", "row", "list", "table"]:
            if re.search(rf"·\s*{name}\s*·", block):
                shape = name
                break

        out.append({
            "id": m.group(1),
            "text": text,
            "sql": sql,
            "asker": asker,
            "ordered": ordered,
            "shape": shape,
            # ADDED_FOR_FINAL counts as "eval". They were held
            # apart while their reference answers were unchecked; verification.md
            # now covers all 54 questions and flags nothing but eight slow
            # queries, so there is no reason left to keep them out. Two further
            # reasons to fold them in: without them the evaluation set measures
            # only five of the eleven error classes, and it is lopsided by tier
            # (3 T2 questions against 11 T3), where with them it is 8, 8, 11, 10.
            # An earlier and the final evaluation then use one instrument, so a
            # change in the number between them is a change in the agent.
            "split": ("dev" if m.group(1) in DEV else
                      "eval" if m.group(1) in EVAL or m.group(1) in ADDED_FOR_FINAL
                      else "unassigned"),
            "scoring": SCORING.get(m.group(1), "auto"),
        })
    return out


_cache = None


def load():
    """All questions, parsed once and kept."""
    global _cache
    if _cache is None:
        _cache = _parse()
    return _cache


def get(which="all"):
    """The questions in one set: "dev", "eval", "all", or a single id."""
    qs = load()
    if which == "all":
        return qs
    if which == "eval-full":
        # the same 37 questions as "eval"; kept as a name for older commands
        return [q for q in qs if q["split"] in ("eval", "eval-full")]
    if re.fullmatch(r"T\d-\d\d", which):
        return [q for q in qs if q["id"] == which]
    return [q for q in qs if q["split"] == which]


def check():
    """Does the split add up, and is anything missing a query it needs?

    Returns a list of problems, empty if there are none. Called by evaluate.py
    before a run, so a typo in DEV or EVAL is caught before the GPU time is
    spent rather than after.
    """
    qs = load()
    ids = {q["id"] for q in qs}
    problems = []

    for name, group in [("DEV", DEV), ("EVAL", EVAL),
                        ("ADDED_FOR_FINAL", ADDED_FOR_FINAL)]:
        for qid in group:
            if qid not in ids:
                problems.append(f"{name} lists {qid}, which is not in questions.md")
    for a, b in [("DEV", DEV), ("EVAL", EVAL), ("ADDED_FOR_FINAL", ADDED_FOR_FINAL)]:
        for c, group in [("DEV", DEV), ("EVAL", EVAL),
                         ("ADDED_FOR_FINAL", ADDED_FOR_FINAL)]:
            if a < c and set(b) & set(group):
                problems.append(f"in both {a} and {c}: {sorted(set(b) & set(group))}")
    for q in qs:
        if q["split"] == "unassigned":
            problems.append(f"{q['id']} is in neither DEV nor EVAL")
        # an auto-scored question with no reference query cannot be scored
        if q["scoring"] == "auto" and not q["sql"]:
            problems.append(f"{q['id']} is auto-scored but has no reference query")
        if q["text"] is None:
            problems.append(f"{q['id']}: could not read the question text")
    for qid in SCORING:
        if qid not in ids:
            problems.append(f"SCORING mentions {qid}, which is not in questions.md")
    return problems


# ---------------------------------------------------------------- terminal

def _summary():
    qs = load()
    print(f"{len(qs)} questions in questions.md\n")

    for which in ["dev", "eval", "eval-full"]:
        group = get(which)
        auto = [q for q in group if q["scoring"] == "auto"]
        hand = [q for q in group if q["scoring"] == "hand"]
        ctrl = [q for q in group if q["scoring"] == "control"]
        print(f"{which:5} {len(group):>3}   "
              f"auto {len(auto)}  ·  hand {len(hand)}  ·  control {len(ctrl)}")
    print()

    print(f"{'id':7} {'split':6} {'scoring':8} {'shape':12} {'ord':4} {'asker':12} question")
    print("-" * 110)
    for q in qs:
        print(f"{q['id']:7} {q['split']:6} {q['scoring']:8} {q['shape']:12} "
              f"{'yes' if q['ordered'] else '':4} {q['asker'][:12]:12} {q['text'][:44]}")

    problems = check()
    print()
    if problems:
        print("PROBLEMS:")
        for p in problems:
            print(f"  - {p}")
    else:
        print("the split adds up and every auto-scored question has a reference query")


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--list" in args:
        for q in get(args[args.index("--list") + 1]):
            print(f"{q['id']}  {q['text']}")
    elif "--sql" in args:
        for q in get(args[args.index("--sql") + 1]):
            print(q["sql"] or "(no reference query)")
    else:
        _summary()
