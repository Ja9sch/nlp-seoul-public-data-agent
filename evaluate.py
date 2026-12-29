"""Run the agent on many questions and score the results.

Why this exists: until now the question and its reference answer were constants
inside the agent, so the agent could only ever be run on one question, and
`--q` scored a new question against the old question's answer. This file holds
the questions instead, hands the agent one at a time, and does the scoring. The
agent never sees the reference while it is working.

Final configuration, as used for the reported evaluation runs
    python evaluate.py --agent agent4 --set eval-full --mechanisms criteria,gloss,memory,schema --tag run1
The default agent is agent4, so --agent agent4 may be left out.
--set takes dev (17 questions), eval or eval-full (the same 37 questions), all,
or one question id. Environment variables: AGENT_BASE_URL and AGENT_MODEL (where
the model is served), AGENT_RESULTS (results folder), SEOUL_DB (path of seoul.db).

Usage
    python evaluate.py --set dev --mechanisms none
    python evaluate.py --set dev --mechanisms selfcheck
    python evaluate.py --set dev --mechanisms grain,selfcheck
    python evaluate.py --set eval --mechanisms selfcheck
    python evaluate.py --set T2-01 --mechanisms none      # one question
    python evaluate.py --set dev --mechanisms none --dry-run   # no model needed
    python evaluate.py --set dev --mechanisms memory,gloss --resume   # continue
    python evaluate.py --set dev --mechanisms memory,gloss --only T2-09,T2-10
    python evaluate.py --set dev --mechanisms memory --tag run2   # repeat

Mechanisms (comma-separated, or "none"):
    gloss       send the column descriptions with the schema
    restate     make the model restate the question first
    memory      ask the model the question with no database first, then verify
    grain       the agent's grain check on COUNT(*) without DISTINCT
    hardcoded   the hand-written feedback for the Jongno station question
    selfcheck   challenge the first answer once, with one general sentence
    schema      the whole schema in the system prompt; withdraws list_tables
    criteria    check each query against the six criteria, at least three times
                before any answer is accepted. Do not combine with selfcheck.

Writes
    results/<set>_<mechanisms>.md     the table and every row's detail
    results/<set>_<mechanisms>/<id>.md  one full transcript per question

--tag puts its value on the end of both names, so running one condition twice
gives results/dev_memory.md and results/dev_memory_run2.md side by side. Use it
for any repeat, including a timestamp from the shell: --tag $(date +%H%M).
--resume needs the same --tag it was given, since that is how it finds the run
it is continuing.

Nothing is overwritten silently: an existing results file is moved aside with a
timestamp, because a run that took twenty minutes of GPU time should not be
lost to a repeated command.
"""
import datetime
import io
import json
import re
import os
import sqlite3
import sys
import time
import traceback
from contextlib import redirect_stdout

import questions

HERE = os.path.dirname(os.path.abspath(__file__))
# Where results go. Settable so that a changed agent writes somewhere of its
# own: two runs made at different times can use different
# code, and keeping both in one folder under names that differ only by a tag
# invites reading one as a continuation of the other. AGENT_RESULTS=results-v2
# keeps a version's runs together and apart.
RESULTS = os.environ.get("AGENT_RESULTS", os.path.join(HERE, "results"))

# Which agent module to import (--agent). The default is the final agent, agent4.py.
DEFAULT_AGENT = "agent4"

# Every mechanism the agent's run() accepts, and the flag name it maps to.
MECHANISMS = ["gloss", "restate", "memory", "grain", "hardcoded", "selfcheck",
              "schema", "criteria"]


def parse_args(argv):
    """Read the command line. Returns a dict, or exits with the usage text."""
    if not argv or "--help" in argv or "-h" in argv:
        sys.exit(__doc__)

    def value(flag, default=None):
        return argv[argv.index(flag) + 1] if flag in argv else default

    which = value("--set", "dev")
    mech_text = value("--mechanisms", "none")

    if mech_text in ("none", ""):
        chosen = []
    else:
        chosen = [m.strip() for m in mech_text.split(",") if m.strip()]
        unknown = [m for m in chosen if m not in MECHANISMS]
        if unknown:
            sys.exit(f"unknown mechanism(s): {', '.join(unknown)}\n"
                     f"known: {', '.join(MECHANISMS)}, or none")

    # --tag is put on the end of the results file and folder name, so the same
    # condition can be run twice without the second run touching the first
    # run's transcripts. Repeating one condition is how the model server is
    # checked for determinism, and without a tag both runs share one folder.
    # The tag becomes part of a file name, so a value that would make a path
    # is refused here rather than failing later with a confusing error.
    tag = value("--tag", "")
    if tag and not re.fullmatch(r"[A-Za-z0-9._-]+", tag):
        sys.exit(f"--tag {tag!r}: letters, numbers, dot, dash and underscore "
                 f"only, because it becomes part of a file name")

    return {
        "set": which,
        "mechanisms": chosen,
        "label": "none" if not chosen else "+".join(sorted(chosen)),
        "agent": value("--agent", DEFAULT_AGENT),
        "limit": int(value("--limit", "0")),
        "dry_run": "--dry-run" in argv,
        "resume": "--resume" in argv,
        "tag": tag,
        # --only T2-09,T2-10,...  runs just those, keeping the set's scoring.
        # For finishing a run that was stopped before --resume existed: the
        # markdown from the first part is still there, and this produces a
        # second file with the rest.
        "only": [s.strip() for s in value("--only", "").split(",") if s.strip()],
    }


def one_question(agent, q, mechanisms, log_path):
    """Run the agent on one question. Returns the agent's result dict.

    The agent's own printing goes to the per-question log rather than the
    screen, because fifteen full transcripts scrolling past is unreadable. The
    progress line printed by the caller is what the screen shows.
    """
    # A question with no reference query is scored by hand; "" tells the agent
    # there is no reference, so it does not print a meaningless one.
    reference_sql = q["sql"] or ""

    buffer = io.StringIO()
    try:
        with redirect_stdout(buffer):
            result = agent.run(
                question=q["text"],
                gloss="gloss" in mechanisms,
                restate="restate" in mechanisms,
                use_grain="grain" in mechanisms,
                use_hardcoded="hardcoded" in mechanisms,
                use_memory="memory" in mechanisms,
                use_selfcheck="selfcheck" in mechanisms,
                schema="schema" in mechanisms,
                use_criteria="criteria" in mechanisms,
                fake=False,
                reference_sql=reference_sql,
                reference_ordered=q["ordered"],
                log_path=log_path)
        result["error"] = None
    except Exception as e:
        # One question failing must not end a twenty-minute run, so the failure
        # is recorded and the sweep carries on. The traceback goes to the log.
        result = {"error": f"{type(e).__name__}: {e}"}
        buffer.write("\n\n*** the run raised an exception ***\n")
        buffer.write(traceback.format_exc())

    # whatever the agent printed, kept beside its log
    result["transcript"] = buffer.getvalue()
    return result


# Comparing a number in the agent's sentence with a number in the rows only
# means something when there is ONE number to compare. A 12-row table holds two
# dozen, every year among them, so a sentence saying "between 2014 and 2025"
# matches by accident. On those shapes the sentence is not scored at all and the
# row comparison stands alone.
SCORABLE_SENTENCE = ("scalar", "row")


def answer_score_applies(q):
    """Is the number in the agent's sentence worth comparing for this question?"""
    return q["shape"] in SCORABLE_SENTENCE


def record_path(out_dir):
    """Where the per-question records live, one JSON object per line.

    The markdown results file is for reading; this is for resuming. A run on a
    slow machine can take ten hours, and a laptop that has to be switched off
    should not throw away eight of them.
    """
    return os.path.join(out_dir, "_rows.jsonl")


def save_row(out_dir, q, r, v):
    """Append one finished question to the record."""
    keep = {k: val for k, val in r.items() if k != "transcript"}
    with open(record_path(out_dir), "a", encoding="utf-8") as f:
        f.write(json.dumps({"q": q, "r": keep, "v": v}, default=str) + "\n")


def load_rows(out_dir):
    """Questions already finished, as (q, r, verdict) triples."""
    path = record_path(out_dir)
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue            # a line half-written when the run was killed
            out.append((rec["q"], rec["r"], rec["v"]))
    return out


def numbers_in(text):
    """Every number in a piece of text, as floats, commas removed."""
    found = []
    for piece in re.findall(r"-?\d[\d,]*\.?\d*", str(text or "")):
        try:
            found.append(float(piece.rstrip(".").replace(",", "")))
        except ValueError:
            continue
    return found


def states_a_number_from(text, rows):
    """Does `text` state a number that appears in `rows`?

    Kept here rather than imported from the agent on purpose: the scorer has to
    be identical whichever agent is being run, or comparing two agents would be
    comparing two scorers as well as two agents.

    Two tolerances — absolute for integers and small values, relative for the
    rounding a model does in prose, so "8.4 per 100,000" matches 8.436.
    """
    if not rows:
        return None
    from_text = numbers_in(text)
    from_rows = [n for row in rows for value in row for n in numbers_in(value)]
    if not from_text or not from_rows:
        return None
    return any(abs(a - b) < 0.01 or (b != 0 and abs(a - b) / abs(b) < 0.005)
               for a in from_text for b in from_rows)


def fidelity(q, r):
    """Did the agent's sentence report the rows the agent itself got?

    This is deliberately NOT a comparison with the reference. Whether the query
    was right is the row comparison's job. This asks only whether the sentence
    is faithful to the result the agent had in front of it — the failure where a
    correct query is followed by a number lifted from the agent's feedback
    instead of from its own rows.

    True / False / None when it cannot be decided.
    """
    if not answer_score_applies(q):
        return None
    if not r.get("agent_rows") or not r.get("answer"):
        return None
    return states_a_number_from(r["answer"], r["agent_rows"])


# ----------------------------------------------- names, not numbers
#
# PROVISIONAL — this rule needs checking against real transcripts before any
# claim rests on it. Of nine hand-written test cases it got eight right; the one
# it fails is comparative phrasing, "Compared with 강남구, 강북구 is cheaper",
# where the answer is named second. Set comparison and substring matching were
# both tried and are worse: substring passes a wrong answer that mentions the
# right district in passing, and set equality fails a correct answer that
# explains itself. First-mentioned is the least bad of the three, not a good one.
#
# It is used ONLY on the memory answer, which has no rows behind it. For every
# other comparison the rows already carry the district name, so nothing here
# affects the main verdict.

_vocabulary = None


def vocabulary():
    """Every district and line name in the database, longest first.

    Read from the data rather than written down, so it stays correct if the
    database changes. Longest first so 영등포구 is matched before 중구 would be
    found inside some other string.
    """
    global _vocabulary
    if _vocabulary is None:
        names = set()
        db = os.environ.get("SEOUL_DB", os.path.join(HERE, "seoul.db"))
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            for sql in ("SELECT DISTINCT 자치구명 FROM station",
                        "SELECT DISTINCT 노선명 FROM station"):
                try:
                    names |= {r[0] for r in con.execute(sql) if r[0]}
                except sqlite3.Error:
                    pass
            con.close()
        except sqlite3.Error:
            pass
        _vocabulary = sorted(names, key=len, reverse=True)
    return _vocabulary


def first_term(text):
    """The database name that appears earliest in the text, or None."""
    hits = [(str(text).index(t), t) for t in vocabulary() if t in str(text or "")]
    return min(hits)[1] if hits else None


def names_in_rows(rows):
    """The database names appearing anywhere in these rows."""
    found = set()
    for row in rows or []:
        for value in row:
            for term in vocabulary():
                if isinstance(value, str) and term in value:
                    found.add(term)
    return found


def memory_named_right(r):
    """Did the memory answer name one of the things the reference names?

    Returns True, False, or None when undecidable. Advisory only.
    """
    wanted = names_in_rows(r.get("reference_rows"))
    if not wanted:
        return None
    said = first_term(r.get("memory_answer"))
    return None if said is None else said in wanted


def memory_verdict(q, r):
    """How the model's unaided answer compares with the database.

    Only meaningful with --mechanisms memory, which asks the question with no
    database access first and records the reply before the loop begins. This is
    the "data checks knowledge" comparison: not whether the agent worked, but
    whether the loop changed anything.

        agreed       recall was already right; the query confirmed it
        corrected    recall was wrong and the agent fixed it — the loop earned
                     its place on this question
        uncorrected  recall was wrong and the agent did not fix it

    Returns None when there is nothing to compare: no memory answer, or an
    answer shape where matching one of many numbers means nothing.
    """
    if not r.get("memory_answer") or not answer_score_applies(q):
        return None
    was_right = states_a_number_from(r["memory_answer"], r.get("reference_rows"))
    if was_right is None:
        # no numbers to compare — try the names instead (provisional, see above)
        was_right = memory_named_right(r)
    if was_right is None:
        return None
    if was_right:
        return "agreed"
    return "corrected" if r.get("query_match") else "uncorrected"


def verdict(q, r):
    """One word for what happened, used in the summary table.

    The row comparison decides right from wrong. The sentence only decides
    between "correct" and "misreported", because a right query reported wrongly
    is a different failure from a wrong query and should not be averaged with
    it. "No answer" is not a failure at all on a question whose correct answer
    is a refusal, which is why those are scored by hand.
    """
    if r.get("error"):
        return "crashed"
    if q["scoring"] in ("hand",):
        return "by hand"            # no automatic verdict is possible
    if r.get("answer") is None:
        return "no answer"          # refused, or ran out of turns
    if not r.get("query_match"):
        return "wrong"              # the rows decide this, nothing else
    # the query was right; was the sentence faithful to its own result?
    return "misreported" if r.get("fidelity") is False else "correct"


def main():
    """Run the chosen questions one by one and write the results file."""
    opts = parse_args(sys.argv[1:])

    problems = questions.check()
    if problems:
        print("questions.py does not add up, so nothing was run:")
        for p in problems:
            print(f"  - {p}")
        sys.exit(1)

    chosen = questions.get(opts["set"])
    if not chosen:
        sys.exit(f"no questions in set {opts['set']!r}. "
                 f"Try dev, eval, all, or a single id like T2-01.")
    if opts["only"]:
        asked = set(opts["only"])
        missing = asked - {q["id"] for q in chosen}
        if missing:
            sys.exit(f"--only lists {', '.join(sorted(missing))}, which are not "
                     f"in set {opts['set']!r}")
        chosen = [q for q in chosen if q["id"] in asked]
    if opts["limit"]:
        chosen = chosen[:opts["limit"]]

    label = f"{opts['set']}_{opts['label']}"
    if opts["only"]:
        label += f"_part{len(opts['only'])}"
    if opts["tag"]:
        label += f"_{opts['tag']}"      # a second run of the same condition
    out_dir = os.path.join(RESULTS, label)
    out_file = os.path.join(RESULTS, f"{label}.md")
    os.makedirs(out_dir, exist_ok=True)

    print(f"agent       {opts['agent']}")
    print(f"set         {opts['set']}  ({len(chosen)} questions)")
    print(f"mechanisms  {opts['label']}")
    print(f"results     {out_file}\n")

    if opts["dry_run"]:
        print("--dry-run: this is what would be run, in order\n")
        for q in chosen:
            ref = "yes" if q["sql"] else "NO REFERENCE (hand-scored)"
            print(f"  {q['id']}  {q['scoring']:8} ref={ref:26} {q['text']}")
        return

    # Importing the agent connects to the model server, so it happens after
    # --dry-run has had its chance to return.
    agent = __import__(opts["agent"])

    # --resume: pick up where a stopped run left off
    done_rows = load_rows(out_dir) if opts["resume"] else []
    if done_rows:
        done_ids = {q["id"] for q, _, _ in done_rows}
        chosen = [q for q in chosen if q["id"] not in done_ids]
        print(f"--resume: {len(done_rows)} already done, {len(chosen)} to go\n")
        if not chosen:
            write_results(out_file, opts, done_rows, 0.0,
                          done=len(done_rows), planned=len(done_rows))
            print(f"nothing left to run. {out_file}")
            return
    elif opts["resume"]:
        print("--resume: no earlier record found, starting from the beginning\n")

    # never overwrite a finished run (but a resumed one appends, so skip this)
    if os.path.exists(out_file) and not done_rows:
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        moved = out_file.replace(".md", f".{stamp}.md")
        os.rename(out_file, moved)
        print(f"(an earlier {os.path.basename(out_file)} was moved to "
              f"{os.path.basename(moved)})\n")

    rows = list(done_rows)      # earlier questions, if resuming
    planned = len(chosen) + len(done_rows)
    started = time.time()
    for i, q in enumerate(chosen, 1):
        log_path = os.path.join(out_dir, f"{q['id']}.md")
        if os.path.exists(log_path):
            os.remove(log_path)         # the agent appends, so start clean

        print(f"[{i}/{len(chosen)}] {q['id']} ... ", end="", flush=True)
        r = one_question(agent, q, opts["mechanisms"], log_path)
        r["fidelity"] = fidelity(q, r)
        r["memory_verdict"] = memory_verdict(q, r)
        v = verdict(q, r)
        secs = r.get("seconds") or 0
        print(f"{v:12} {secs:5.0f}s  {q['text'][:48]}")

        with open(log_path, "a", encoding="utf-8") as f:
            f.write("\n\n<!-- captured screen output -->\n")
            f.write(r.pop("transcript", ""))

        rows.append((q, r, v))
        save_row(out_dir, q, r, v)      # so --resume can pick this up
        # rewrite after every question: an interrupted run still leaves a
        # readable file behind, which matters on a slow machine
        write_results(out_file, opts, rows, time.time() - started,
                      done=len(rows), planned=planned)

    total = time.time() - started
    write_results(out_file, opts, rows, total,
                  done=len(rows), planned=planned)
    print(f"\n{len(rows)} questions in {total/60:.1f} min")
    print(f"written: {out_file}")


def write_results(path, opts, rows, total, done=None, planned=None):
    """The results file: the counts, the table, then each question in full.

    Called after every question so that an interrupted run is not lost. When
    `done` is fewer than `planned`, the file says so at the top rather than
    looking like a complete result.
    """
    auto = [(q, r, v) for q, r, v in rows if q["scoring"] == "auto"]
    correct = [x for x in auto if x[2] == "correct"]

    out = [f"# {opts['set']} · mechanisms: {opts['label']}", "",
           f"- agent: `{opts['agent']}`",
           f"- run: {datetime.datetime.now():%Y-%m-%d %H:%M}",
           f"- {len(rows)} questions in {total/60:.1f} minutes", ""]
    if planned and done and done < planned:
        out += [f"> **INCOMPLETE — {done} of {planned} questions.** This file is "
                f"rewritten after each question, so it is a partial result, not "
                f"a finished run.", ""]

    if auto:
        out.append(f"**{len(correct)} of {len(auto)} auto-scored questions "
                   f"correct.** Controls and hand-scored questions are listed "
                   f"but not counted in that figure.")
        out.append("")

    # how the verdicts fell, which says more than one percentage
    counts = {}
    for _, _, v in rows:
        counts[v] = counts.get(v, 0) + 1
    out += ["| verdict | n |", "|---|---|"]
    for v in sorted(counts, key=lambda k: -counts[k]):
        out.append(f"| {v} | {counts[v]} |")
    out.append("")

    # the memory layer's own result, which is a finding in its own right
    mem = [(q, r) for q, r, _ in rows if r.get("memory_verdict")]
    if mem:
        tally = {}
        for _, r in mem:
            tally[r["memory_verdict"]] = tally.get(r["memory_verdict"], 0) + 1
        out += ["## The memory layer", "",
                "What the model answered with no database access, compared with "
                "the reference. This measures the model's unaided recall and "
                "whether the loop changed it — not whether the agent worked.", "",
                "| | n |", "|---|---|"]
        for k in ["agreed", "corrected", "uncorrected"]:
            if k in tally:
                out.append(f"| {k} | {tally[k]} |")
        out += ["", "*Rows marked `by name` were decided by the provisional "
                "first-mentioned rule, not by comparing numbers — treat those "
                "as advisory and read the transcript.*", "",
                "| id | memory said | decided by | the loop | reference |",
                "|---|---|---|---|---|"]
        for q, r in mem:
            ref = str(r.get("reference_rows") or "")[:40]
            how = ("by number"
                   if states_a_number_from(r["memory_answer"],
                                           r.get("reference_rows")) is not None
                   else "by name")
            out.append(f"| {q['id']} | {str(r['memory_answer'])[:50]} | {how} | "
                       f"{r['memory_verdict']} | {ref} |")
        out.append("")

    out += ["## Every question", "",
            "**rows** — the agent's rows against the reference query's rows. "
            "This is the measure.  \n"
            "**sentence** — the number the agent stated against **its own** "
            "rows, not the reference: whether it reported faithfully what it "
            "got. `n/a` where the answer is a table or a list, because matching "
            "any one of two dozen numbers means nothing.  \n"
            "Whether the agent's *interpretation* is any good is not scored "
            "here — read the transcript.", "",
            "| id | scoring | verdict | rows | sentence | turns | s | question |",
            "|---|---|---|---|---|---|---|---|"]
    for q, r, v in rows:
        def mark(x):
            return {True: "match", False: "NO", None: "—"}[x]
        # "n/a" rather than a verdict where the sentence cannot be scored
        answer_cell = (mark(r.get("fidelity"))
                       if answer_score_applies(q) else "n/a")
        out.append(
            f"| {q['id']} | {q['scoring']} | {v} | "
            f"{mark(r.get('query_match'))} | {answer_cell} | "
            f"{r.get('turns', '—')} | {(r.get('seconds') or 0):.0f} | "
            f"{q['text']} |")
    out.append("")

    out += ["## Detail", ""]
    for q, r, v in rows:
        out += [f"### {q['id']} · {v}", "",
                f"*{q['text']}*", "",
                f"- asked by: {q['asker']}  ·  shape: {q['shape']}  ·  "
                f"scoring: {q['scoring']}"]
        if r.get("error"):
            out += [f"- **crashed:** {r['error']}", ""]
            continue
        if r.get("fidelity") is False:
            out.append("- **the stated number is not in the agent's own rows**")
        if r.get("answer_match") is False and r.get("query_match"):
            out.append("- the stated number does not match the reference either")
        if r.get("memory_answer"):
            note = (f"  ({r['memory_verdict']})" if r.get("memory_verdict") else "")
            out.append(f"- from memory: {r['memory_answer']}{note}")
        out.append(f"- answer: {r.get('answer') or '(none accepted)'}")
        if r.get("attempted") and r.get("attempted") != r.get("answer"):
            out.append(f"- last offered: {r['attempted']}")
        if r.get("first_answer"):
            out.append(f"- before the self-check: {r['first_answer']}")
        if r.get("fired_feedback"):
            # which mechanism actually spoke, and when. With the precedence bug
            # this was unknowable from the outside: grain could run and be
            # discarded, so a mechanism comparison measured the wrong thing.
            spoke = ", ".join(f"{m} (turn {t})" for t, m in r["fired_feedback"])
            out.append(f"- feedback that fired: {spoke}")
        if r.get("refusals"):
            out.append(f"- answers refused for having no query: {r['refusals']}")
        if r.get("stalled"):
            out.append("- the model stopped replying")
        out.append("")
        if q["sql"]:
            out += ["reference query:", "", "```sql", q["sql"], "```", ""]
        out += ["the agent's query:", "",
                "```sql", r.get("agent_query") or "(the agent never ran one)",
                "```", "",
                f"full transcript: `{opts['set']}_{opts['label']}/{q['id']}.md`",
                ""]

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
