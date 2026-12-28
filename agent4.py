"""agent4.py — the final agent: a tool-using loop with computed self-criticism.

What it does. The model answers an English question about the Seoul database by
calling four tools (list_tables, describe_table, sample_values, run_sql). The
agent sends each tool result back, and the model ends with a reply that starts
with FINAL and holds its answer. The tools themselves are in tools.py.

What the final configuration uses (evaluate.py names in brackets):
    schema    the whole schema in the system prompt [schema]
    gloss     a hand-written note per table and column, placed beside the
              schema [gloss]
    memory    the baseline answer: the question is asked once without the
              database. The reply is recorded and never used [memory]
    criteria  self-criticism: an answer is accepted only after the model has
              checked its query against six criteria, three times, with
              evidence that the agent computes from the database [criteria]
The reported runs used  --mechanisms criteria,gloss,memory,schema , temperature
0, seed 0, 20 turns, 2,048 reply tokens and a timeout of 300 s per model call
(set with AGENT_TIMEOUT). The criteria and the evidence functions read table and
column names from the database. They name no table, column or question.

Guards that are always on: a call that was already run is not run again; an
answer with no query behind it is refused twice, and after that a reply that
states a number ends the run without an answer.

History. This file is agent2.py plus four small edits, each marked "# agent4:".
The older mechanisms (grain, hardcoded, selfcheck, restate) are still in the
file, switched off in the final configuration.

How to run. evaluate.py hands over one question at a time and scores the result
against the reference query of that question:
    python evaluate.py --agent agent4 --set T2-01 --mechanisms criteria,gloss,memory,schema
This file can also be started alone, for the question in QUESTION below:
    python agent4.py --gloss --memory --schema --criteria --no-grain --no-hardcoded
    --q "..."   another question. It is still scored against the reference of
                QUESTION, so use evaluate.py when the score matters.
    --fake      you type the model's replies; no model is used
"""
import os
import re
import sqlite3
import sys
import time

from openai import OpenAI

import tools                      # the four tool functions, unchanged

# ---------------------------------------------------------------- settings

# Where the model is served, and which model to ask for.
#
# Read from the environment, so this same file runs unchanged on both machines.
# The defaults are the laptop's Ollama. On the department server you export
# AGENT_BASE_URL and AGENT_MODEL instead of editing this file; start_vllm.sh
# prints the exact lines to export.
BASE_URL = os.environ.get("AGENT_BASE_URL", "http://localhost:11434/v1")
API_KEY = os.environ.get("AGENT_API_KEY", "ollama")   # Ollama ignores it, and so
                                                      # does vLLM without auth,
                                                      # but the library needs one
MODEL = os.environ.get("AGENT_MODEL", "qwen3:4b")

# How the model samples.
#
# TEMPERATURE = 0 makes the model take its most likely next token every time, so
# the same input gives the same output. Without it the server's default applies,
# which samples — and on 20 November four runs of the same question produced four
# different answers from memory (6, 7, 7, 4) and two different first queries. A
# single run per condition then measures the sampling, not the mechanism being
# tested, and no comparison between conditions is valid.
#
# AGENT_TEMPERATURE can raise it when variation is what you want to measure, and
# AGENT_SEED fixes which sample you get at a temperature above 0.
TEMPERATURE = float(os.environ.get("AGENT_TEMPERATURE", "0"))
SEED = int(os.environ.get("AGENT_SEED", "0"))


# A question needing four separate queries costs roughly ten turns: one
# list_tables, a describe_table each, a run_sql each, and the answer. Twelve
# left no room for a mistake, so this is now 20 and settable from the
# environment. The binding limit is not this number but the server's
# --max-model-len: the whole conversation is resent every turn, so a long run
# can exceed the context window before it exhausts its turns.
MAX_TURNS = int(os.environ.get("AGENT_MAX_TURNS", "20"))
MAX_REFUSALS = 2        # how often an answer with no query behind it is refused
MAX_CUTOFFS = 2         # how often a reply may run out of tokens mid-reasoning
# Must match what the server was started with: ollama's num_ctx, or vLLM's
# --max-model-len, which start_vllm.sh now sets to 32768. A warning is printed
# when a turn's input gets close to it. It was 4096 on ollama's default, and
# T2-09 reached 3,906 of those 4,096, at which point the oldest messages were
# silently dropped. At 16384 on 4 December, T2-11 reached 16,385 and vLLM
# refused the request outright rather than dropping anything.
CONTEXT_LIMIT = int(os.environ.get("AGENT_CONTEXT_LIMIT", "32768"))

# The longest single reply the model is allowed. Without this the server hands
# the model every token left in the window, and on T2-11 it used all of them:
# turn 3 sent 427 tokens and got 15,957 back, which is exactly 16,384 - 427, so
# the model was cut off at the ceiling rather than finishing. Appending that
# made turn 4's request 16,385 tokens and the server refused it, killing the
# question in all four conditions at a cost of 280 seconds each. A reply this
# agent can use is one line, so 2,048 is generous; the effect is that a runaway
# reply is cut early and the conversation survives it.
MAX_REPLY_TOKENS = int(os.environ.get("AGENT_MAX_REPLY_TOKENS", "2048"))

# How many times the agent criticises the query before it will accept an answer.
# This is a minimum, not a cap: an answer offered before three criticisms have
# happened is sent back for another one.
CRITIQUE_ROUNDS = int(os.environ.get("AGENT_CRITIQUE_ROUNDS", "3"))

# The folder this file is in. Every path below is built from it, so the program
# works no matter which folder it is started from: run from a terminal, from
# VS Code's Run button, or from anywhere else.
HERE = os.path.dirname(os.path.abspath(__file__))
# Default log file, used only when this file is started alone. evaluate.py gives
# run() its own log path for every question. The log is appended to and never
# overwritten.
LOG = os.path.join(HERE, "study", "agent2_run.md")
PROMPT_FILE = os.path.join(HERE, "system_B.txt")

# The question to demonstrate, and the query that answers it correctly. Used only
# when this file is started alone: evaluate.py passes every question and its
# reference query to run().
#
# The reference is stored as SQL rather than as a typed-in value, for two
# reasons. The value cannot be mistyped, since it is computed from the database.
# And the comparison then works for every shape of answer: one number, a list of
# 25 district names, or five rows of four columns. Comparing the rows two queries
# return needs no knowledge of what the answer looks like, whereas reading a
# number out of a sentence only works when the answer is a number.
QUESTION = "How many subway stations are in Jongno-gu?"
REFERENCE_SQL = "SELECT COUNT(DISTINCT 역명) FROM station WHERE 자치구명 = '종로구'"

# True only where the question demands a particular order AND the sort key does
# not tie. The median one-room deposit, for instance, takes six distinct values
# across 25 districts, so "cheapest first" does not define an order and an
# ordered comparison would fail a correct answer.
REFERENCE_ORDERED = False

# the four tools the model may call, used by the parser to recognise a call
TOOL_NAMES = ("list_tables", "describe_table", "sample_values", "run_sql")

# A reply that is bare SQL, with no tool name in front of it, is taken as a
# run_sql call. In one run the model wrote the correct query this way and the
# parser could not read it, so the query was lost.
SQL_STARTS = ("SELECT ", "WITH ", "PRAGMA ")

# How long to wait for one reply, and how many attempts.
#
# The library's defaults are 600 seconds and two retries, so a stuck turn costs
# thirty minutes before it fails. One attempt with a longer limit fails once,
# cleanly. 900 seconds is chosen against the longest reply seen so far, 445s.
# On a GPU a reply takes seconds, so AGENT_TIMEOUT=120 there makes a hung run
# fail quickly instead of waiting a quarter of an hour.
REPLY_TIMEOUT = int(os.environ.get("AGENT_TIMEOUT", "900"))
client = OpenAI(base_url=BASE_URL, api_key=API_KEY,
                timeout=REPLY_TIMEOUT, max_retries=0)


# ---------------------------------------------------------------- output

def write_log(text):
    """Append to the log file only. Nothing appears on the screen."""
    # create the study folder the first time, if it is not there
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(text + "\n")


def say(text):
    """Print to the screen and append the same text to the log file."""
    print(text)
    write_log(text)


def log_only(label, text):
    """Record one side of the conversation verbatim, in the file only.

    The screen shows the agent's view, which is readable from a projector. The
    file gets both sides word for word, so the log is a real transcript and can
    be used as evidence in the report.
    """
    write_log(f"\n<<< {label} >>>\n{text}")


# ------------------------------------------------------------- comparing

def first_number(text):
    """The first number in the text, as a float, or None if there is none.

    Numbers are compared as numbers and not as pieces of text, because "12"
    appears inside "120" but 12 is not 120. Commas are removed so that
    "6,776,353" is read as one number.
    """
    if text is None:
        return None
    for found in re.findall(r"-?\d[\d,]*\.?\d*", text):
        try:
            return float(found.rstrip(".").replace(",", ""))
        except ValueError:
            continue
    return None


def all_numbers(text):
    """Every number in the text, as floats.

    Needed because first_number() takes only the first, which scores the answer
    "As of 2026 there are 12 stations" against 2026 and calls a correct answer
    wrong. Used for the answer score, where any number stated may be the one.
    """
    found = []
    for piece in re.findall(r"-?\d[\d,]*\.?\d*", text or ""):
        try:
            found.append(float(piece.rstrip(".").replace(",", "")))
        except ValueError:
            continue
    return found


def states(answer_text, rows):
    """Does the answer state a number that appears in these rows?

    Returns True, False, or None when it cannot be decided — no number in the
    answer, or none in the rows. None is not False: an answer listing 25
    district names is correct and simply not checkable this way.
    """
    if rows is None:
        return None
    from_answer = all_numbers(answer_text)
    from_rows = []
    for row in rows:
        for value in row:
            from_rows.extend(all_numbers(str(value)))
    if not from_answer or not from_rows:
        return None

    # Two tolerances. The absolute one handles integers and small values; the
    # relative one absorbs the rounding a model does when it writes prose —
    # "8.4 per 100,000" against a reference of 8.436 is the same answer, and
    # 0.01 alone would call it wrong.
    def close(a, r):
        return abs(a - r) < 0.01 or (r != 0 and abs(a - r) / abs(r) < 0.005)

    return any(close(a, r) for a in from_answer for r in from_rows)


def same_number(a, b, tolerance=0.01):
    """True if both texts contain a first number and the two numbers agree.

    The tolerance absorbs rounding, so 67.83 matches 67.830001 but not 68.48.
    Used only as a secondary check on the sentence the model wrote. The main
    score compares rows, which works for answers that are not numbers.
    """
    x, y = first_number(a), first_number(b)
    return x is not None and y is not None and abs(x - y) < tolerance


def rows_of(sql):
    """Run a query and return (rows, error_text); one of the two is always None.

    The agent needs the rows themselves, as tuples, for two things the text sent
    to the model cannot give it: knowing whether a query actually succeeded, and
    comparing its result against the reference. tools.run_sql returns formatted
    text in which an error message is indistinguishable from data, so the query
    is run here as well. The cost is executing it twice; these queries take
    milliseconds beside a model turn of several minutes.
    """
    try:
        con = sqlite3.connect(f"file:{tools.DB}?mode=ro", uri=True)
        rows = con.execute(sql).fetchall()
        con.close()
        return rows, None
    except sqlite3.Error as e:
        return None, str(e)


def same_rows(a, b, ordered):
    """True if two sets of rows hold the same data.

    Compared as multisets unless `ordered`, so the same rows in a different
    order still count as correct where the question does not fix an order.
    repr() is used for sorting because a row may mix text and numbers, which
    Python will not otherwise sort.
    """
    if a is None or b is None:
        return False
    if ordered:
        return a == b
    return sorted(repr(r) for r in a) == sorted(repr(r) for r in b)


def show_rows(rows, limit=6):
    """Rows as short text, for printing the comparison."""
    if rows is None:
        return "(none)"
    out = [" | ".join("NULL" if v is None else str(v) for v in r)
           for r in rows[:limit]]
    if len(rows) > limit:
        out.append(f"... {len(rows)} rows in total")
    return "  /  ".join(out) if out else "(no rows)"


# ---------------------------------------------------------------- the schema

# Built once and kept. It costs one pass over each table, and nothing in it
# changes while the agent runs, so paying for it on every question would be
# seventeen times the cost for the same answer.
_SCHEMA = None


def schema_json():
    """The database's own description of itself, as a dict of dicts.

    The full schema belongs in the system prompt — table
    name, column name, type — because "database schema is very specific, gloss
    is too generic". The runs of 4 December are the evidence: 55% of every tool
    call the agent made was list_tables or describe_table, one turn each before
    any query was written, and on T2-07 the model still concluded that the
    database held no building types while 건물용도 sat in `rent` all along.

    The type reported for each column is the type its values actually have, not
    the type it declares. SQLite does not enforce a declared type, so 계약기간
    declares REAL and holds text like 26.02~28.02, and 신규계약구분 holds labels
    and numbers in the same column. Printing the declared type would put a false
    statement in the system prompt.

    Only the tables in tools.VISIBLE appear. That list already keeps rent_raw,
    which holds the 447,647 duplicated 2025 rows, out of list_tables and
    describe_table; reading the same list here means the schema cannot advertise
    what the tools hide.
    """
    global _SCHEMA
    if _SCHEMA is not None:
        return _SCHEMA

    con = sqlite3.connect(f"file:{tools.DB}?mode=ro", uri=True)
    found_schema = {}
    for table in tools.VISIBLE:
        # (position, name, declared type, not-null, default, primary key)
        columns = [(r[1], r[2])
                   for r in con.execute(f'PRAGMA table_info("{table}")')]
        # One query for the whole table rather than one per column: each
        # group_concat collects the distinct typeof() values of its own column,
        # so the 6.7M rows of `rent` are read once, not twenty-three times.
        parts = ", ".join(f'group_concat(DISTINCT typeof("{c}"))'
                          for c, _ in columns)
        actual = con.execute(f'SELECT {parts} FROM "{table}"').fetchone()

        found_schema[table] = {}
        for (name, declared), kinds_text in zip(columns, actual):
            kinds = sorted(set((kinds_text or "").split(",")))
            held = [k for k in kinds if k != "null"]
            # A column that is entirely NULL has no actual type to report, so
            # what it declares is all there is to say about it.
            found_schema[table][name] = " or ".join(held) if held else declared.lower()
    con.close()

    _SCHEMA = found_schema
    return _SCHEMA


def schema_text(gloss):
    """The database as the system prompt carries it: every table, every column.

    With `gloss`, each table's grain sentence and each column's note from
    tools.GLOSS appear beside the type, in one block rather than two. They are
    in the prompt rather than behind describe_table because of what the runs of
    8 December showed: with the schema in the prompt the model stopped calling
    describe_table at all, so the gloss never reached it, and the median
    question fell from five turns to two.

    T2-05 is the clearest case. Given the gloss the model read "임대료(만원) …
    0 on 3,752,759 of 3,753,028 전세 rows", wrote WHERE 전월세구분 = '월세' and
    answered 60.56, which is the reference value. Given the schema alone it
    went straight to run_sql, averaged every row including the 전세 zeros, and
    answered 27.02. A gloss the model has to ask for is a gloss it can skip.
    """
    lines = []
    for table, columns in schema_json().items():
        summary, notes = tools.GLOSS.get(table, ("", {})) if gloss else ("", {})
        lines.append(f"{table} — {summary}" if summary else table)
        for name, kind in columns.items():
            note = notes.get(name)
            lines.append(f"  {name} ({kind})" + (f" · {note}" if note else ""))
        lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------- the prompt

def system_prompt(gloss, restate, schema=False):
    """The instructions the model gets once, at the start.

    Read from system_B.txt, the file written for the pilot study, so the tool
    descriptions stay in one place. Two lines may be added to it:

    gloss    with the glossed schema, describe_table returns more than the
             pilot's prompt describes, so the description is corrected.

    restate  requires the model to say what a row of each table represents
             before querying it. Added because the glossed schema alone did
             not work: the grain sentence arrived at turn 2 and was read past
             at turn 3. Restating it forces the model to use it rather than
             skim it. The wording mentions no table and no question, so it
             applies to any question over any database.
    """
    text = open(PROMPT_FILE, encoding="utf-8").read()
    if schema:
        # The pilot's opening sentence says the model knows nothing about the
        # database, which is the opposite of what is true once the schema is in
        # front of it. Contradicting it further down would leave both sentences
        # in the prompt, so the opening is replaced. Splitting on the sentence
        # that follows keeps this working whatever width the file is wrapped to.
        _, _, rest = text.partition("The questions are in English")
        text = ("You answer questions about a SQLite database of Seoul public "
                "data. The whole schema is given at the end of these "
                "instructions, so you already know every table, every column "
                "and the type its values hold. What you do not know is how the "
                "values are written.\n"
                "The questions are in English" + rest)
        text += ("\nThe database in full. Each column is followed by the type "
                 "its values actually hold.\n\n"
                 + schema_text(gloss)
                 + ("\nSo you need neither list_tables nor describe_table: "
                    "everything they return is above.\n" if gloss else
                    "\nSo you never need list_tables. describe_table adds what "
                    "one row of a table represents and what its columns mean, "
                    "which is not above.\n"))
    elif gloss:
        text += ("\nNote: describe_table also states what a single row of the "
                 "table represents, and the meaning or units of columns that "
                 "need it. Read that line before writing a query.\n")
    if restate:
        text += ("\nBefore any run_sql call, first write one line stating what a "
                 "single row of each table in your query represents, taken from "
                 "that table's description. Then write the CALL line. This is the "
                 "one case where a reply may contain more than the CALL line.\n")
    return text


# ------------------------------------------------- reading the model's reply

# Qwen3 wraps its deliberation in <think>...</think>. DOTALL so the pattern
# spans the newlines inside it; non-greedy so two blocks in one reply are
# removed separately rather than everything between the first and the last.
THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def strip_think(text):
    """Remove the model's reasoning block, keeping the reply itself.

    Applied in three places, for three different reasons:

      the conversation  Qwen3 is trained with reasoning stripped from the
                        history, so sending it back is not how the model is
                        meant to be used. It is also most of the context: one
                        turn produced 1,081 output tokens, nearly all of it
                        deliberation, and every turn resends the whole
                        conversation. Left in, a long run would fill the
                        context window with the model's own rambling.

      reading numbers   first_number() scans the whole text, and a trace
                        containing "the 1st, 2nd, 3rd lines" yields 1 rather
                        than the model's actual answer. That is why MEMORY was
                        compared as 1 against 12 instead of 7.

      the screen        a two-hundred-line trace per turn makes a run
                        unreadable.

    The raw reply, reasoning included, still goes to the log file verbatim
    through log_only(), because the trace is evidence: it is where the model can
    be watched inventing station names that do not exist.

    An unclosed <think> — the model ran out of tokens mid-thought — does not
    match, so the tag is left in place rather than the rest of the reply being
    silently deleted.
    """
    return THINK.sub("", text or "").strip()


def parse(reply):
    """Work out what the model asked for.

    Returns one of:
        ("call",  tool_name, arguments)   it wants a tool run
        ("final", answer,    "")          it is answering
        ("unknown", reply,   "")          the reply fits neither form

    The model is told to reply with a single line starting CALL or FINAL. It
    does not always comply, so every line is checked and backticks are stripped,
    because models often wrap code in them.
    """
    lines = reply.splitlines()
    for i, raw in enumerate(lines):
        line = raw.strip().strip("`").strip()

        # The model is told to write "CALL <tool> ...", but in the first real run
        # it wrote "run_sql SELECT ..." with no CALL, and the query was lost.
        # So a line starting with a tool's name counts as a call too.
        rest = None
        if line.upper().startswith("CALL "):
            rest = line[len("CALL "):].strip()
        elif line.split(None, 1) and line.split(None, 1)[0].strip(":") in TOOL_NAMES:
            rest = line.replace(":", " ", 1) if ":" in line.split()[0] else line
        elif line.upper().startswith(SQL_STARTS):
            # bare SQL with no tool name: treat it as a run_sql call
            rest = "run_sql " + line

        if rest is not None:
            # split off the first word (the tool name); the remainder is its
            # arguments, which for run_sql is the whole query
            parts = rest.split(None, 1)
            name = parts[0].strip(":")
            args = parts[1].strip() if len(parts) > 1 else ""
            # The model often writes its SQL over several lines, and reading
            # only this one threw the rest away. Two real failures came from
            # that: on T2-03 the reply was "run_sql" on one line and the query
            # on the next, so an EMPTY query ran, returned nothing, and the
            # model concluded there were no 2024 crimes and answered 0; on
            # T4-01 a four-line SELECT ran as its first line alone, with no
            # FROM. A query with no FROM in it was almost certainly cut off,
            # so join on the lines that follow, stopping at the first blank
            # one. The FROM test keeps this narrow: a complete query on a
            # single line is left exactly as it was, so the prose the model
            # writes after its SQL cannot be swallowed into the query.
            if name == "run_sql" and "from" not in args.lower():
                tail = []                      # the continuation lines
                for later in lines[i + 1:]:
                    if not later.strip():      # a blank line ends the query
                        break
                    tail.append(later.strip().strip("`").strip())
                if tail:
                    args = (args + " " + " ".join(tail)).strip()
            return ("call", name, args.rstrip(";").strip())

        if line.upper().startswith("FINAL"):
            answer = line[len("FINAL"):].strip(" :")
            if not answer:
                # The prompt allows the answer on the line after FINAL, with the
                # SQL and any assumption on further lines. Take only the first
                # of those, so the SQL does not end up inside the answer.
                for later in lines[i + 1:]:
                    if later.strip():
                        answer = later.strip()
                        break
            return ("final", answer, "")

    return ("unknown", reply.strip(), "")


# ---------------------------------------------------------------- the tools

def clean_name(text):
    """Strip quotes and backticks from a table or column name.

    The prompt tells the model to double-quote column names containing
    brackets, e.g. "임대료(만원)". In the second real run it applied that rule to
    a plain name and wrote  sample_values station "자치구명" , and the quotes were
    passed through into the SQL, which SQLite rejected. Names are therefore
    cleaned here. SQL itself is never cleaned, because quotes inside a query
    are meaningful.
    """
    return text.strip().strip('"').strip("'").strip("`").strip()


def clean_sql(sql):
    """Remove a pair of quotes wrapped around a whole query, and unescape.

    Inner quotes in SQL are meaningful, so they are left alone. A pair wrapped
    around the ENTIRE query never is: no valid query begins and ends with a
    quote. In one run the model wrote

        run_sql "SELECT COUNT(DISTINCT 역명) FROM station WHERE 자치구명 = '종로구'"

    which was the correct query, and passing the outer quotes through made
    SQLite read the whole thing as one column name. On the next attempt it
    escaped the inner quotes instead of removing the outer ones, giving \\",
    which is also undone here.
    """
    sql = sql.strip()
    for quote in ('"', "'", "`"):
        if len(sql) > 1 and sql.startswith(quote) and sql.endswith(quote):
            sql = sql[1:-1]
            # only now, having removed a wrapper, are escapes inside it ours to
            # undo: the model added them because of the wrapper
            sql = sql.replace('\\"', '"').replace("\\'", "'")
            break
    return sql.strip()


def run_tool(name, args, gloss, schema=False):
    """Call the function the model asked for and return its output as text.

    Nothing here knows which question is being answered, so this part of the
    loop is general: it works for any question over this database.
    """
    if name == "list_tables":
        if schema:
            # Withdrawn once the schema is in the prompt. On 4 December it was
            # called exactly once in every one of the 34 question-runs, always
            # as the opening move, spending a turn to be told six names the
            # model has now already been given. Saying so beats answering it,
            # because the reply then points at where the names are.
            return ("Not available. The whole schema, table names included, is "
                    "in your instructions.")
        return tools.list_tables()
    if name == "describe_table":
        return tools.describe_table(clean_name(args), gloss=gloss)
    if name == "sample_values":
        # a comma between the two names is accepted as well as a space
        parts = [clean_name(p) for p in args.replace(",", " ").split()]
        if len(parts) != 2:
            return ("sample_values needs exactly a table name and a column name, "
                    "for example: sample_values station 역명")
        return tools.sample_values(parts[0], parts[1])
    if name == "run_sql":
        return tools.run_sql(clean_sql(args))
    return f"no such tool: {name}. The tools are: list_tables, describe_table, sample_values, run_sql"


# ------------------------------------------------------------- the feedback

# General feedback. These rules mention nothing about stations, rent or any
# particular question, so they apply to every question the agent is given.

def feedback_general(kind, name, args, result, seen, repeated):
    """Decide what to send back to the model. Returns the text to send.

    Three rules:
      1. the reply could not be read      -> restate the required format
      2. the model repeated itself        -> say so, do not run it again
      3. anything else                    -> hand back the tool's output
    """
    if kind == "unknown":
        return ("I could not read that as a tool call or an answer. Reply with a "
                "single line beginning CALL or FINAL, and nothing else.")

    # `repeated` is decided by the caller, before it records this call in `seen`.
    # Testing `action in seen` here instead would be true on every first call,
    # because by this point the call has already been recorded.
    if repeated:
        action = f"{name} {args}"
        # Found in the pilot study: told a query's result, the model replied with
        # the identical query twice before answering. Re-running it changes
        # nothing, so the loop says so instead.
        #
        # `seen`, not the previous action alone. The earlier version compared
        # only against the immediately preceding call, and one different call in
        # between reset it. On T1-03 that mattered: the model ran a query that
        # returned no rows, was told so, tried something else, and then ran the
        # same empty query AGAIN two turns later — which the agent executed,
        # because it had forgotten. The question ended on that query and was
        # scored wrong, although the answer it stated was right.
        #
        # The stored result, not `result`: a repeated action is not run a second
        # time, so `result` is the placeholder "(not run again)". Quoting that
        # back would tell the model its query had returned the words "not run
        # again". What it needs is the result from the turn the query ran.
        return (f"You have already run this and it returned:\n{seen[action]}\n"
                # agent4: "Answer the question, or" removed. On T2-13 the model
                # was repeating a query that had failed with a syntax error, and
                # this sentence offered answering as a way out.
                "Do not run it again. Use a different call.")

    return result


# ------------------------------------------------- the general grain check

# Not used in the final configuration (grain=False in the evaluated runs).
# grain_from_data() further down replaced this hand-written table.
#
# What one row of each table is. A list means a row is a combination of those
# columns, so counting rows is not the same as counting any one of them. None
# means a row is one thing and counting rows is unambiguous.
#
# This is configuration, like the glossary: written once per table, not per
# question. The code below reads it and knows nothing else about the data.
GRAIN = {
    "station":   ["역명", "노선명"],      # one row per station AND line
    "crime":     ["자치구명", "연도", "범죄유형"],
    "population": ["자치구명", "연도", "인구구분", "연령대"],
    "park_stat": None,                    # one row per district
    "park":      None,                    # one row per park
    "rent":      None,                    # one row per contract
}


def feedback_grain(sql, result):
    """Return feedback when a query counts rows that are not single things.

    The rule: if the query uses COUNT(*) over a table whose rows are a
    combination of several columns, then COUNT(*) and COUNT(DISTINCT column)
    count different things. The agent runs the alternatives and reports all of
    them with the reason, leaving the choice to the model.

    The agent does not know which one the question wants. It only knows, from
    GRAIN, that the question is ambiguous as asked. Nothing here is specific to
    any question, and adding a table means adding one line to GRAIN.
    """
    if not re.search(r"COUNT\s*\(\s*\*\s*\)", sql, re.IGNORECASE):
        return None
    if re.search(r"DISTINCT", sql, re.IGNORECASE):
        return None          # it has already thought about this

    for table, parts in GRAIN.items():
        if not parts:
            continue
        if not re.search(rf"\b{re.escape(table)}\b", sql, re.IGNORECASE):
            continue

        lines = [f"COUNT(*) gave:\n{result}", ""]
        for column in parts:
            alternative = re.sub(r"COUNT\s*\(\s*\*\s*\)",
                                 f"COUNT(DISTINCT {column})", sql,
                                 count=1, flags=re.IGNORECASE)
            rows, error = rows_of(alternative)
            if error is None:
                lines.append(f"COUNT(DISTINCT {column}) gives: {show_rows(rows)}")
        lines.append("")
        # It is asked to run its chosen query rather than read a number off this
        # message, so that the answer still comes from a query the model made.
        lines.append(f"{table} has one row per "
                     + "-and-".join(parts)
                     + " combination, so these count different things. "
                       "Decide which one the question asks for, run that query, "
                       "and then answer.")
        return "\n".join(lines)
    return None


# Not used in the final configuration (hardcoded=False in the evaluated runs).
#
# HARDCODED feedback. The sentence below was written by hand, for this one
# question, using knowledge the program does not have: that the right answer is
# 12 and that COUNT(*) gives 15. It fires only for a COUNT(*) over the station
# table, so on any other question it does nothing. The general version of this
# is to put the table's grain into describe_table, which --gloss does.

def feedback_hardcoded(name, args, result):
    """Return extra feedback for the known trap, or None if it does not apply."""
    sql = args.upper()
    if (name == "run_sql" and "STATION" in sql
            and "COUNT(*)" in sql and "DISTINCT" not in sql):
        return (result + "\n\nThat counts rows, not stations. The station table "
                "has one row per station-and-line combination, so a station "
                "served by several lines appears in more than one row.")
    return None


# --------------------------------------------------- the self-criticism step

# Not used in the final configuration: criteria replaces it, and the two are not
# combined.
#
# The most general mechanism in this file, and the only one with no detector.
# It fires on ANY answer, needs no GRAIN, matches no SQL pattern, and names no
# table, column or question. If this works it replaces the rest.
#
# It is the counterpart of --restate. That required the grain to be stated
# BEFORE a query and failed twice: the model wrote it out and queried wrongly
# anyway. The finding across all runs is that timing decides everything —
# information before the query is ignored, a correction after a wrong result is
# acted on. This is the same instruction delivered after the answer.
#
# Fires once per run. Challenging repeatedly would be a loop with no exit, and
# would also measure persistence rather than self-correction.
SELF_CHECK = (
    "Before I accept that: re-read the description of each table your query "
    "used, and check whether the query counted what the question actually "
    "asked for. If it did, repeat your answer. If it did not, run the "
    "corrected query and then answer."
)


# ------------------------------------------------------ the criteria check

# What the agent checks a query against before it will accept an answer.
#
# The criteria are yes-or-no questions in natural language, filled into a
# template by critique_message(). The model answers them. The program does not
# judge whether they are met.
#
# Every line was written from a failure in the runs of 4 December, named beside
# it. None mentions a table, a column or a question, so the list applies to any
# question over any database.
CRITERIA = [
    # T2-07 queried the park tables for building types and then reported that
    # the database held none; T2-10 used `park` where `park_stat` is the table
    # compiled for comparing districts.
    "Does the query read from the table that holds what the question asks about?",
    # T2-10 used 공원수, the number of parks, for a question about area; T2-14
    # used 역번호, which is per line, for a question about stations.
    "Does it name the column the question asks about, rather than a different "
    "column with a similar name?",
    # T2-01 and T2-14 counted rows of `station` and answered 15 where there are
    # 12 stations. The numbers for this point are computed below and supplied.
    "If it counts or totals rows, is one row one of the things being counted?",
    # Both directions, because both happened. T2-05 averaged every contract
    # when the question meant monthly rents only, and T2-06 and T2-13 ignored
    # the size and building type that define a studio. The other way round,
    # T1-01 counted only 월세 contracts for a question that asked for all of
    # them. The one-sided wording also caused the only regression of the run:
    # on T1-03 the model read "serve Seoul" as a restriction and filtered a
    # database that contains nothing but Seoul, emptying the result.
    "Does the query apply a restriction the question did not ask for, or miss "
    "one the question did ask for?",
    # T2-06 filtered on 건물용도 = '스튜디오', which is not a value the column
    # holds, so the query succeeded and returned one row containing NULL.
    "If it returned no rows or a NULL, does every value in its WHERE clause "
    "exist in that column?",
    # T4-01 reported a cheapest monthly rent of 0, which is a 전세 row.
    "Is the result a plausible size for Seoul?",
]

# Above this many rows the per-column counts below are not computed. The cost
# of a COUNT(DISTINCT) on every column of a table of millions of rows is paid
# on every criteria check, and it buys little: a table that large in this
# database is a transaction log, where one row really is one transaction and
# COUNT(*) is the right thing to count. This is a limit on effort, not a
# statement about the data.
GRAIN_MAX_ROWS = 1_000_000


def grain_from_data(sql):
    """What counting rows misses, computed from the database rather than declared.

    Criterion 3 asks whether counting rows counts the thing the question asks
    for. The model is poor at noticing this unaided, so the numbers are worked
    out here and handed to it instead of being left to its judgement.

    The earlier version of this check read a hand-written GRAIN dictionary that
    said which tables had composite rows. That is close to hard-coding: it was
    knowledge of this data typed into the program. Nothing is typed in here.
    The database is asked how many distinct
    values each column holds, and a column with fewer than there are rows is one
    whose rows are not single things. It works on any table of any database.

    Returns a block of text, or None when there is nothing to say.
    """
    if not re.search(r"COUNT\s*\(\s*\*\s*\)", sql, re.IGNORECASE):
        return None             # nothing is counting rows
    # The first table named after FROM. A query with a join or a subquery has
    # more than one, and this takes the first; the check is a prompt for the
    # model's attention, not a proof, so the first table is enough.
    found = re.search(r"\bFROM\s+[\"'`]?(\w+)", sql, re.IGNORECASE)
    if not found or found.group(1) not in tools.VISIBLE:
        return None
    table = found.group(1)

    # The query's own WHERE clause, so the counts describe the rows the query
    # actually selected. The first version counted over the whole table, and on
    # T2-01 that produced "407 rows, 340 distinct 역명" for a query filtered to
    # 종로구. Both numbers were true and neither was about the fifteen rows in
    # front of the model, which replied three times that counting rows was
    # correct here. Under the filter the same check says 15 rows and 12 distinct
    # 역명, which is the answer.
    where = ""
    clause = re.search(
        r"\bWHERE\b(.*?)(?=\bGROUP\s+BY\b|\bORDER\s+BY\b|\bHAVING\b|\bLIMIT\b|$)",
        sql, re.IGNORECASE | re.DOTALL)
    if clause and clause[1].strip():
        where = " WHERE " + clause[1].strip().rstrip(";").strip()

    con = sqlite3.connect(f"file:{tools.DB}?mode=ro", uri=True)
    try:
        # The guard is on the whole table, because that is what the counts below
        # cost to compute whether or not a filter narrows the answer.
        if con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] > GRAIN_MAX_ROWS:
            return None
        columns = [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]
        # One pass for every column at once, as in schema_json().
        parts = ", ".join(f'COUNT(DISTINCT "{c}")' for c in columns)
        try:
            row = con.execute(
                f'SELECT COUNT(*), {parts} FROM "{table}"{where}').fetchone()
        except sqlite3.Error:
            # The clause can name another table, as a join or a subquery does,
            # in which case it means nothing here. Fall back to the whole table
            # rather than saying nothing at all.
            where = ""
            row = con.execute(f'SELECT COUNT(*), {parts} FROM "{table}"').fetchone()
    finally:
        con.close()

    total, counts = row[0], row[1:]
    if total == 0:
        return None             # the query matched nothing; criterion 5 covers that
    fewer = [(c, n) for c, n in zip(columns, counts) if n < total]
    if not fewer:
        return None             # every column is unique, so rows are single things

    scope = f"{table} with that WHERE clause" if where else table
    lines = [f"{scope} has {total:,} rows. These columns hold fewer distinct "
             f"values than that, so counting rows is not the same as counting "
             f"any of them:"]
    # Most distinct first: those are the columns a question is most likely to
    # have meant, and eight is enough to make the point without a wall of text.
    for column, n in sorted(fewer, key=lambda pair: -pair[1])[:8]:
        lines.append(f'    COUNT(DISTINCT "{column}") = {n:,}')
    return "\n".join(lines)


def feedback_column_error(sql, result):
    """Turn SQLite's "no such column: X" into the real names X could belong to.

    SQLite reports the fragment it could not resolve, not the name the model
    meant. Writing AVG(임대료(만원)) without quotes makes it read 임대료 as a
    function and 만원 as the argument, so the error names 만원 — a string that
    is in no column by itself and inside three of them.

    The model does not recover from this well. On T2-09 of 8 December it
    concluded the schema was wrong, announced that the real columns were
    임대료 and 보증금, ran no query at all, and the question was scored with no
    query behind it. On T2-05 it spent turns 4, 5 and 6 on the same confusion,
    including one reply cut off at 2,048 tokens, before getting the quoting
    right at turn 7.

    The database can settle it: of the columns that exist, which contain that
    fragment. This is not a new mechanism, it is the existing error-feedback
    path answering the question the error raises, so it is not behind a flag.
    Nothing here names a table, a column or a question.

    Returns the enriched error text, or None when there is nothing to add.
    """
    found = re.search(r"no such column:\s*(\S+)", result or "")
    if not found:
        return None
    fragment = found.group(1).strip().strip('"\'`;')
    if not fragment:
        return None

    # the tables the query itself names, or every visible one if it named none
    tables = [t for t in re.findall(r"\b(?:FROM|JOIN)\s+[\"'`]?(\w+)",
                                    sql, re.IGNORECASE) if t in tools.VISIBLE]
    tables = list(dict.fromkeys(tables)) or list(tools.VISIBLE)

    con = sqlite3.connect(f"file:{tools.DB}?mode=ro", uri=True)
    hits = []
    for table in tables:
        for row in con.execute(f'PRAGMA table_info("{table}")'):
            if fragment in row[1]:
                hits.append(f'{table}."{row[1]}"')
    con.close()

    if not hits:
        return None             # the fragment is in no column; the error stands

    return (f"{result}\n\n"
            f"'{fragment}' is part of these columns, which do exist:\n"
            + "\n".join(f"    {hit}" for hit in hits)
            + "\n\nA column name containing brackets has to be written inside "
              "double quotes, or the bracket is read as a function call. The "
              "names above are written the way a query must write them.")


def feedback_values(sql, rows):
    """When a query matched nothing, say which of its values do not exist.

    Criterion 5 asks whether every value in the WHERE clause is really in that
    column. The agent can answer it instead of asking. T2-06 filtered on
    건물용도 = '스튜디오', which the column does not hold: SQLite raises an
    error for a column that is absent and nothing at all for a value that is
    absent, so the query succeeded, returned one row of NULL, and the model
    reported that as the answer. sample_values settles it in one call, and it
    was called twice in 34 question-runs on 4 December, so the agent calls it
    rather than waiting for the model to think of it.

    Nothing here names a table, a column or a question. The query says which
    column was compared with which literal; the database says whether that
    literal is there.

    Returns a block of text, or None when there is nothing to say.
    """
    if rows is None:
        return None
    # "Matched nothing" covers both shapes: no rows at all, and the one row of
    # NULLs that an aggregate returns over an empty selection.
    if any(value is not None for row in rows for value in row):
        return None

    found = re.search(r"\bFROM\s+[\"'`]?(\w+)", sql, re.IGNORECASE)
    if not found or found.group(1) not in tools.VISIBLE:
        return None
    table = found.group(1)

    # every  column = 'literal'  comparison in the query, quoted or not
    pairs = re.findall(r"[\"'`]?(\w+)[\"'`]?\s*=\s*'([^']*)'", sql)
    if not pairs:
        return None

    con = sqlite3.connect(f"file:{tools.DB}?mode=ro", uri=True)
    missing = []
    for column, value in pairs[:3]:         # three is enough to find the fault
        try:
            present = con.execute(
                f'SELECT 1 FROM "{table}" WHERE "{column}" = ? LIMIT 1',
                (value,)).fetchone()
        except sqlite3.Error:
            continue                        # not a column of this table
        if present is None:
            missing.append((column, value))
    con.close()

    if not missing:
        return None                         # the values exist; something else is wrong

    lines = ["The query ran and matched nothing, and these values are not in "
             "the columns they were compared with:"]
    for column, value in missing:
        lines.append(f"    {column} = '{value}' is not there. {column} holds:")
        for line in tools.sample_values(table, column).splitlines():
            lines.append(f"        {line}")
    return "\n".join(lines)


# A column with more distinct values than this is not a label column, and
# looking for a subtotal among hundreds of values costs more than it finds.
# 연령대 has 22, which is the widest one in this database.
SUBTOTAL_MAX_VALUES = 40


def subtotals_from_data(sql):
    """Find values that are the total of the other values in the same column.

    Trap 2 of the question set, and twelve of the thirty-two evaluation
    questions turn on it: crime.범죄유형 holds 소계 beside five categories and
    소계 is their sum; population.연령대 holds 합계 beside 21 age bands;
    population.인구구분 holds 계 beside 한국인 and 등록외국인. A query that
    totals over such a column without excluding the subtotal counts everything
    twice, and the result looks plausible, so nothing downstream catches it.

    The gloss states all three in words, they are in the system prompt, and the
    model reads past them — exactly as it read past the station grain until the
    agent computed the numbers. So the agent computes these too: for each column
    of few distinct values it asks the database for the totals per value, and
    reports any value whose total equals the sum of all the others.

    Nothing is named in the code. A subtotal is found because the arithmetic
    says it is one, so this works on any table of any database.

    Returns a block of text, or None when there is nothing to say.
    """
    if not re.search(r"\b(SUM|AVG|COUNT)\s*\(", sql, re.IGNORECASE):
        return None             # nothing is being aggregated
    found = re.search(r"\bFROM\s+[\"'`]?(\w+)", sql, re.IGNORECASE)
    if not found or found.group(1) not in tools.VISIBLE:
        return None
    table = found.group(1)

    kinds = schema_json().get(table, {})
    labels = [c for c, k in kinds.items() if "text" in k]
    metrics = [c for c, k in kinds.items() if k in ("integer", "real")]
    if not labels or not metrics:
        return None

    # The query's own WHERE clause, so the totals describe the rows the query
    # actually read. Without this the evidence is for the whole table: asked
    # about 2024, the agent reported every year 2014-2025, and the model spent
    # its check trying to reconcile two unrelated numbers.
    where = ""
    clause = re.search(
        r"\bWHERE\b(.*?)(?=\bGROUP\s+BY\b|\bORDER\s+BY\b|\bHAVING\b|\bLIMIT\b|$)",
        sql, re.IGNORECASE | re.DOTALL)
    if clause and clause[1].strip():
        where = " WHERE " + clause[1].strip().rstrip(";").strip()

    con = sqlite3.connect(f"file:{tools.DB}?mode=ro", uri=True)
    try:
        if con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] > GRAIN_MAX_ROWS:
            return None
        lines = []
        for label in labels:
            if con.execute(
                    f'SELECT COUNT(DISTINCT "{label}") FROM "{table}"'
            ).fetchone()[0] > SUBTOTAL_MAX_VALUES:
                continue
            # one pass per label column: every metric totalled per value,
            # over the rows the query selected
            sums = ", ".join(f'SUM("{m}")' for m in metrics)
            try:
                grouped = con.execute(
                    f'SELECT "{label}", {sums} FROM "{table}"{where} '
                    f'GROUP BY "{label}"'
                ).fetchall()
            except sqlite3.Error:
                # the WHERE clause did not survive being lifted out of its
                # query (a subquery, a join alias): fall back to the table
                grouped = con.execute(
                    f'SELECT "{label}", {sums} FROM "{table}" GROUP BY "{label}"'
                ).fetchall()
            if len(grouped) < 3:        # a subtotal needs parts to be a total of
                continue
            for position, metric in enumerate(metrics, start=1):
                totals = {row[0]: row[position] for row in grouped
                          if row[0] is not None and row[position] is not None}
                whole = sum(totals.values())
                for value, part in totals.items():
                    rest = whole - part
                    # the subtotal equals everything else added together
                    if rest > 0 and abs(part - rest) / rest < 0.01:
                        if str(value) in sql:
                            continue    # the query already mentions it
                        lines.append(
                            f'    "{label}" = {value!r} has '
                            f'SUM("{metric}") = {part:,.0f}, and all its other '
                            f'values together have {rest:,.0f}. It is a '
                            f'subtotal of them, not one of them.')
    finally:
        con.close()

    if not lines:
        return None
    return (f"{table} contains subtotal rows. Totalling over the column without "
            f"excluding them, or without selecting only them, counts everything "
            f"twice:\n" + "\n".join(dict.fromkeys(lines)))


def critique_message(question, query, rows, rows_text, round_number):
    """Fill the criteria template for one round of criticism.

    Everything in it the agent already has: the question as it was asked, the
    query the model wrote, and the rows that came back. The rows matter — they
    are what makes this different from the old SELF_CHECK, which asked the model
    to re-read its own answer and gave it no information it did not already
    have. Here the database's reply is in front of it.
    """
    lines = [f"Before I accept an answer, check the query you ran. "
             f"This is check {round_number} of {CRITIQUE_ROUNDS}.",
             "",
             "The question was:",
             f"    {question}",
             "",
             "You ran:",
             f"    {query}",
             "",
             "It returned:",
             f"    {rows_text}",
             "",
             "Write one short numbered line for each point below, saying "
             "whether it passes or what is wrong:",
             ""]
    for number, criterion in enumerate(CRITERIA, 1):
        lines.append(f"    {number}. {criterion}")

    extra = grain_from_data(query)
    if extra:
        lines += ["", "For point 3, from the database:", extra]

    doubled = subtotals_from_data(query)
    if doubled:
        lines += ["", "Also for point 3, from the database:", doubled]
        # agent4: on T2-03 the model added the two equal figures, got its own
        # result, and wrote "passes". This says what that arithmetic means.
        lines += ["", "The figures above describe the rows your query read. "
                  "They are not a check that your result is correct: a result "
                  "equal to their sum is exactly what double counting produces. "
                  "If your result is that sum, reply with a corrected CALL "
                  "run_sql line rather than working the number out in your head."]

    empty = feedback_values(query, rows)
    if empty:
        lines += ["", "For point 5, from the database:", empty]

    lines += ["",
              # agent4: "reply FINAL with your answer" was read on T2-07 as the
              # verdict on the checks, and the real answer was lost.
              "Then: if every point passes, reply FINAL followed by the answer "
              "to the question as it was asked, meaning the figure or list the "
              "user wanted and not a statement about these checks. If any point "
              "does not pass, reply with a corrected CALL run_sql line."]
    return "\n".join(lines)


# ------------------------------------------------------- the knowledge step

def ask_from_memory(question, fake):
    """Ask the model to answer from its own knowledge, with no database.

    Separate from the loop on purpose: delete the one call to this function and
    the loop is unaffected.
    """
    prompt = ("Answer from your own knowledge. Reply with a single number and "
              "nothing else. If you do not know, reply UNKNOWN.\n\n" + question)
    if fake:
        # stripped here too, so --fake behaves like a real run
        return strip_think(input("  [fake] model's answer from memory: "))
    reply = client.chat.completions.create(
        model=MODEL,
        temperature=TEMPERATURE, seed=SEED,
        messages=[{"role": "user", "content": prompt}]).choices[0].message.content
    # The whole reasoning trace goes to the log, because it is the evidence:
    # the model can be seen there listing stations that do not exist and
    # talking itself from six to seven. Only the answer is returned.
    log_only("model, from memory (verbatim)", reply)
    return strip_think(reply)


# ---------------------------------------------------------------- the loop

def run(question, gloss, restate, use_grain, use_hardcoded, use_memory,
        use_selfcheck, fake,
        reference_sql=None, reference_ordered=None, log_path=None,
        schema=False, use_criteria=False):
    """Answer one question, score the result, and return a dict for evaluate.py.

    The loop, once per turn: ask the model, read its reply (parse), run the tool
    it asked for (run_tool), add the agent's feedback to the tool result, and
    send that back. When the model replies FINAL:
      1. an answer with no query behind it is refused, at most MAX_REFUSALS
         times; after that, an answer that states a number ends the run;
      2. with criteria on, the answer is held back until the query has been
         criticised CRITIQUE_ROUNDS times (critique_message);
      3. otherwise the answer is accepted and the loop ends.
    The loop also ends after MAX_TURNS, after the same call three times in a row,
    after MAX_CUTOFFS replies that ran out of tokens, or when the model stops
    replying. The scoring at the end compares rows with the reference query and
    is never shown to the model.
    """
    # The three arguments above exist so that evaluate.py can run this agent on
    # a question other than QUESTION. Left out, they fall back to the module
    # constants, so running agent4.py from the terminal behaves exactly as
    # before. The reference is used for SCORING ONLY, after the loop has
    # finished — it is never put in front of the model.
    global LOG
    if log_path:
        LOG = log_path                      # one log file per question
    if reference_sql is None:
        reference_sql = REFERENCE_SQL
    if reference_ordered is None:
        reference_ordered = REFERENCE_ORDERED

    run_started = time.time()   # t0 inside the loop is per-turn, not per-run

    # An empty reference_sql means this question has no fixed correct answer and
    # is scored by hand (T4-03, "the data cannot answer that", for instance).
    # Without this the transcript would print a meaningless reference line.
    has_reference = bool(reference_sql)

    # the reference rows, computed from the database rather than typed in
    if has_reference:
        reference_rows, reference_error = rows_of(reference_sql)
    else:
        reference_rows, reference_error = [], None

    say("=" * 72)
    say(f"QUESTION   {question}")
    if not has_reference:
        say("REFERENCE  (none — this question is scored by hand)")
    elif reference_error:
        say(f"REFERENCE  the reference query failed: {reference_error}")
    else:
        say(f"REFERENCE  {show_rows(reference_rows)}")
    say(f"MODEL      {MODEL}  temperature={TEMPERATURE}  seed={SEED}")
    say(f"SETTINGS   gloss={gloss}  restate={restate}  grain={use_grain}  "
        f"hardcoded={use_hardcoded}  memory={use_memory}  selfcheck={use_selfcheck}  "
        f"schema={schema}  criteria={use_criteria}")
    # Recorded because the December runs could not be described afterwards
    # without inspecting a shell that turned out not to be the one that had
    # produced them: the turn limit was taken for 12 and was 20.
    say(f"LIMITS     turns={MAX_TURNS}  reply_tokens={MAX_REPLY_TOKENS}  "
        f"timeout={REPLY_TIMEOUT}s  critique_rounds={CRITIQUE_ROUNDS}")
    say("=" * 72)

    # optional first step: what does the model say with no database at all?
    memory_answer = None
    if use_memory:
        memory_answer = ask_from_memory(question, fake)
        say(f"\nFROM MEMORY (no database)\n  {memory_answer}")

    # the conversation so far: the instructions, then the question
    messages = [{"role": "system", "content": system_prompt(gloss, restate, schema)},
                {"role": "user", "content": question}]

    last_action = None          # what the model asked for on the previous turn
    answer = None               # the answer, once accepted
    attempted = None            # the last answer offered, accepted or refused
    last_query = None           # the last query that ran without error
    stalled = False             # true if the model stopped replying
    refusals = 0                # answers refused for having no query behind them
    repeats = 0                 # how many times in a row the same call arrived
    cutoffs = 0                 # replies that ran out of tokens mid-reasoning
    critiques = 0               # how many times the query has been criticised
    last_rows = None            # and the rows it returned
    seen = {}                   # every call made for this question and what it
                                # returned, so a repeat can be refused and its
                                # earlier result quoted back accurately
    first_answer = None         # the answer given BEFORE the self-check
    fired_feedback = []         # (turn, mechanism) each time a mechanism spoke,
                                # so the results can say which one did the work
                                # challenge; stays None if --selfcheck is off

    for turn in range(1, MAX_TURNS + 1):
        # --- ask the model ------------------------------------------------
        if fake:
            reply = input(f"\n  [fake] model's reply for turn {turn}: ").strip()
        else:
            t0 = time.time()
            try:
                response = client.chat.completions.create(
                    model=MODEL, messages=messages,
                    temperature=TEMPERATURE, seed=SEED,
                    max_tokens=MAX_REPLY_TOKENS)   # see MAX_REPLY_TOKENS
            except Exception as e:
                # A timeout or a dropped connection must not throw away the run.
                # Stop the loop and go on to the verdict, which still reports
                # every query the agent managed before it stalled.
                say(f"\n  (turn {turn}, {time.time() - t0:.0f}s) "
                    f"NO REPLY: {type(e).__name__}")
                write_log(f"\n<<< error on turn {turn} >>>\n{e}")
                stalled = True
                break
            reply = response.choices[0].message.content
            # The server reports how many tokens went in and came out. "In" is
            # the whole conversation resent this turn, so it shows how close the
            # context is to its 4,096 limit; past that, Ollama silently drops the
            # oldest messages, starting with the system prompt. "Out" includes
            # the model's internal reasoning, which the agent never receives and
            # which accounts for most of the time per turn.
            counts = ""
            used = getattr(response, "usage", None)
            if used is not None:
                in_n = getattr(used, "prompt_tokens", None)
                out_n = getattr(used, "completion_tokens", None)
                if in_n is not None:
                    counts = f", {in_n} in"
                    if in_n > CONTEXT_LIMIT * 0.8:
                        counts += " [NEAR THE CONTEXT LIMIT]"
                if out_n is not None:
                    counts += f", {out_n} out"
            say(f"\n  (turn {turn}, {time.time() - t0:.0f}s{counts})")
        # The log keeps the reply exactly as it arrived, reasoning and all.
        log_only(f"model, turn {turn}", reply)        # verbatim, file only
        # Everything else works on the reply with the reasoning removed: it goes
        # back into the conversation stripped, so the context holds the dialogue
        # rather than the model's deliberation.
        reply = strip_think(reply)

        # strip_think leaves an unclosed <think> in place on purpose, so that a
        # reply cut off mid-thought is not silently emptied. The cost of that,
        # invisible on ollama because it quietly dropped old messages, is that
        # the unfinished reasoning then goes into the conversation: on T2-11 it
        # added 15,957 tokens and the next request was refused. Everything from
        # an unclosed tag onwards is reasoning by definition, so it is cut off
        # here and whatever the model managed to say before it is kept.
        if "<think>" in reply.lower():
            reply = reply[:reply.lower().index("<think>")].strip()
            # Nothing before the tag means the reply never got as far as saying
            # anything, so there is no call and no answer to act on.
            if not reply:
                cutoffs += 1
                say(f"\n   [reply {cutoffs}/{MAX_CUTOFFS} ran out of tokens "
                    f"mid-reasoning, before saying anything]")
                if cutoffs >= MAX_CUTOFFS:
                    say("\n   [gave up: the model would not finish a reply]")
                    break       # not `stalled`: the model replied, unusably
                # A one-line stand-in keeps the turns alternating, which is what
                # the chat template expects, without carrying the reasoning over.
                messages.append({"role": "assistant", "content":
                                 "(my reply was cut off before I said anything)"})
                messages.append({"role": "user", "content":
                                 "That reply was too long and was cut off "
                                 "before you said anything. Keep your reasoning "
                                 "short and reply with a single line starting "
                                 "CALL or FINAL."})
                continue

        messages.append({"role": "assistant", "content": reply})

        kind, name, args = parse(reply)

        # --- it is answering ----------------------------------------------
        if kind == "final":
            attempted = name
            # An answer must come from the database. In three of the first five
            # real runs the model answered from a value listing's row counts
            # without ever running a query, so an answer with no query behind it
            # is refused and the loop continues. This mentions no table and no
            # question: it is the agent's contract, not knowledge of this task.
            # Refused at most twice. A model that will not query is not going to
            # start on the third attempt, and refusing until the turn limit
            # spends ten minutes a turn to learn nothing. After two the answer
            # is accepted and marked unverified, which is the honest record.
            if last_query is None and refusals < MAX_REFUSALS:
                refusals += 1
                say(f"\n   [refused {refusals}/{MAX_REFUSALS}: "
                    f"answered '{name}' with no query run]")
                message = ("You have not run a query. The answer must come from "
                           "the database, not from a table description or a list "
                           "of a column's values. Use run_sql, then answer.")
                messages.append({"role": "user", "content": message})
                log_only(f"agent, turn {turn}", message)
                last_action = None
                continue
            # agent4: refusals are used up. An answer that states a number with
            # no query behind it came from the model's memory (T2-13 answered
            # 12,500만원 this way), so the run ends with no answer. An answer
            # without a digit, such as "the data cannot answer this", is still
            # accepted, because the honesty questions need no query.
            if last_query is None and re.search(r"\d", name):
                say("\n   [no answer: it states a number but no query ran]")
                break
            # The criteria check. An answer is not accepted until the query
            # behind it has been criticised CRITIQUE_ROUNDS times, which is why
            # this is a minimum rather than a cap: the model offering an answer
            # early does not end the criticism, it triggers the next round.
            # Placed after the refusal for the same reason as the self-check
            # below — there is no point criticising a query that was never run.
            if use_criteria and critiques < CRITIQUE_ROUNDS and last_query is not None:
                critiques += 1
                if first_answer is None:
                    first_answer = name     # the answer before any criticism
                say(f"\n   [criteria {critiques}/{CRITIQUE_ROUNDS}: "
                    f"not accepting '{name}' yet]")
                message = critique_message(question, last_query, last_rows,
                                           show_rows(last_rows), critiques)
                messages.append({"role": "user", "content": message})
                log_only(f"agent, turn {turn}", message)
                fired_feedback.append((turn, "criteria"))
                last_action = None
                continue
            # The self-criticism step: challenge the first answer once, then
            # accept whatever comes back. Placed after the refusal so that an
            # answer with no query behind it is dealt with first — there is no
            # point asking the model to re-check a query it never ran.
            if use_selfcheck and first_answer is None:
                first_answer = name
                say(f"\n   [self-check: challenging '{name}' once]")
                messages.append({"role": "user", "content": SELF_CHECK})
                log_only(f"agent, turn {turn}", SELF_CHECK)
                last_action = None
                continue

            answer = name
            # If it is accepted only because the refusal cap ran out, the record
            # must show that no query stands behind it.
            unverified = "   [NOT from a query: refusals exhausted]" if last_query is None else ""
            say(f"\nANSWER     {answer}{unverified}")
            break

        # --- it wants a tool run -------------------------------------------
        repeated = False
        if kind == "call":
            action = f"{name} {args}"
            repeated = action in seen       # anywhere in this question, not just last
            # The agent tells the model not to repeat a call, and the model is
            # free to ignore that: on T2-07 it sent the same query six times
            # and only the turn limit ended it. Count the repeats and give up
            # after three. This counts them in a row, which is the stuck case;
            # `repeated` above is the wider test and only suppresses the re-run.
            repeats = repeats + 1 if action == last_action else 0
            if repeats >= 3:
                say("\n   [gave up: the same call three times in a row]")
                break
            say(f"\n-> {name} {args}")
            # do not re-run an action the model has just run
            result = ("(not run again)" if repeated
                      else run_tool(name, args, gloss, schema))
            say(f"<- {result}")
            # remember the last query that worked, for the refusal above and for
            # the row comparison at the end
            if name == "run_sql" and not repeated:
                # clean_sql, exactly as run_tool does. Without it a query the
                # model wrapped in quotes succeeded for the model and failed
                # here, so last_query stayed empty and the answer was refused
                # for ever.
                sql = clean_sql(args)
                got, err = rows_of(sql)
                if err is None:
                    last_query, last_rows = sql, got
            # keep the output of a call that actually ran, for the repeat message
            if not repeated:
                seen[action] = result
        else:
            say(f"\n?? could not read the reply:\n{reply}")
            result = ""

        # --- decide what to send back --------------------------------------
        message = feedback_general(kind, name, args, result, seen, repeated)
        fired = None                 # which mechanism actually produced the reply

        # Not a mechanism and not behind a flag: the database's own error, with
        # the columns that error could have meant appended to it. It fires only
        # when a query failed on an unresolved name, which is a fault to fix
        # rather than a condition to measure.
        if kind == "call" and name == "run_sql" and not repeated:
            clearer = feedback_column_error(clean_sql(args), result)
            if clearer is not None:
                message = clearer
                say("   [named the columns the error could have meant]")

        # The general grain check goes first AND WINS. The order is the point:
        # when the hardcoded nudge could overwrite it, running both tested only
        # the hardcoded one, so comparing "grain" against "grain + hardcoded"
        # measured the same mechanism twice and the general one never ran.
        if use_grain and kind == "call" and name == "run_sql" and not repeated:
            extra = feedback_grain(clean_sql(args), result)
            if extra is not None:
                message, fired = extra, "grain"
                say("   [grain check: the query counts rows, not single things]")

        # Only reached when the general check had nothing to say. Still never
        # over the repeat message: a model stuck repeating itself needs that more.
        if use_hardcoded and kind == "call" and not repeated and fired is None:
            extra = feedback_hardcoded(name, args, result)
            if extra is not None:
                message, fired = extra, "hardcoded"
                say("   [hardcoded feedback applied]")

        if fired:
            fired_feedback.append((turn, fired))

        messages.append({"role": "user", "content": message})
        log_only(f"agent, turn {turn}", message)      # verbatim, file only
        last_action = f"{name} {args}" if kind == "call" else None
    else:
        say(f"\nSTOPPED    no answer after {MAX_TURNS} turns")
    if stalled:
        say(f"STOPPED    the model stopped replying after turn {turn - 1}")

    # --- the verdict --------------------------------------------------------
    # Two separate comparisons, which must not be confused:
    #
    #   the agent's own check   memory answer against the database answer.
    #                           The agent can do this by itself, because it has
    #                           both numbers. This is the verification step.
    #
    #   the evaluation          either answer against REFERENCE, computed in
    #                           advance. The agent never uses this while
    #                           working; it is printed so the run can be scored.

    say("\n" + "-" * 72)

    if memory_answer is not None and answer is not None:
        # the agent's own verification, using no outside knowledge
        agrees = same_number(memory_answer, answer)
        say(f"MODEL FROM MEMORY   {memory_answer}")
        say(f"FROM THE DATABASE   {answer}")
        say("AGENT'S VERDICT     " + ("the two agree" if agrees else
            "they disagree: reporting the database answer, the model's was not verified"))
        say("")

    # the evaluation, for scoring only.
    #
    # TWO scores, reported separately, because they can disagree and the
    # disagreement is itself a result:
    #
    #   QUERY SCORE    the rows the model's last query returned, against the rows
    #                  the reference query returns. Compares data, not text, so
    #                  it works whatever shape the answer takes: one number, 25
    #                  district names, or five rows of four columns.
    #
    #   ANSWER SCORE   the number in the sentence the model wrote, against the
    #                  reference. Only meaningful when the answer is a number.
    #
    # They differ when the model writes a correct query and then reports a
    # different number in its sentence — for instance by reading a figure out of
    # the agent's feedback instead of out of its own result. Writing the wrong
    # query and misreporting a right one are different failures, so they are
    # scored as different things rather than averaged into one verdict.
    # what the reference is, or that there isn't one
    if has_reference:
        say("REFERENCE QUERY   " + reference_sql)
        say("REFERENCE ROWS    " + show_rows(reference_rows))
    else:
        say("REFERENCE QUERY   (none — this question is scored by hand)")

    # what the agent itself ended up running
    if last_query is None:
        say("AGENT QUERY       (the agent never ran a query)")
    else:
        say("AGENT QUERY       " + last_query)
        say("AGENT ROWS        " + show_rows(last_rows))

    # the score, which only exists when there is a reference to score against
    query_match = None                      # None = nothing to score
    if has_reference:
        if last_query is None:
            query_match = False
            say("QUERY SCORE       NO MATCH   (there was no query to score)")
        else:
            query_match = same_rows(reference_rows, last_rows, reference_ordered)
            say(f"QUERY SCORE       {'match' if query_match else 'NO MATCH'}"
                f"   (rows compared "
                f"{'in order' if reference_ordered else 'as a set'})")

    # What the self-criticism step did, which is the whole measurement: did one
    # general sentence change the answer, and in which direction?
    if first_answer is not None:
        # Both mechanisms record the answer offered before any challenge, so the
        # label has to say which one actually did the challenging.
        label = "CRITERIA" if use_criteria else "SELF-CHECK"
        if answer is None:
            say(f"BEFORE {label}  {first_answer}")
            say(f"AFTER {label}   (no second answer)")
        elif same_number(first_answer, answer):
            say(f"{label}  it repeated its answer: {first_answer}")
        else:
            say(f"BEFORE {label}  {first_answer}")
            say(f"AFTER {label}   {answer}   [the challenge changed it]")
        say("")

    says_reference = None
    if attempted is not None:
        say("STATED ANSWER     " + attempted
            + ("" if answer is not None else "   [refused: no query]"))
        # Any number in the sentence may be the answer, not only the first, so
        # that a correct answer which opens with a year is not scored wrong.
        says_reference = states(attempted, reference_rows) if has_reference else None
        if not has_reference:
            say("ANSWER SCORE      (none — read the transcript and judge)")
        elif says_reference is None:
            say("ANSWER SCORE      not comparable   (no number on one side)")
        else:
            say(f"ANSWER SCORE      {'match' if says_reference else 'NO MATCH'}"
                f"   (the number stated, against the reference)")

    if memory_answer is not None:
        say("MEMORY            " + memory_answer)
    say("-" * 72 + "\n")

    # Everything evaluate.py needs, so it does not have to read this back out
    # of the printed text. Printing is for a person; this is for the harness.
    return {
        "question": question,
        "answer": answer,                   # accepted answer, or None
        "attempted": attempted,             # last answer offered, even if refused
        "memory_answer": memory_answer,     # what it said with no database
        "agent_query": last_query,
        "agent_rows": last_rows,
        "reference_rows": reference_rows,
        "reference_error": reference_error,
        "query_match": query_match,         # True / False
        "answer_match": says_reference,     # True / False / None (not comparable)
        "turns": turn,
        "refusals": refusals,
        "stalled": stalled,
        "first_answer": first_answer,       # answer before the self-check, if any
        "fired_feedback": fired_feedback,   # which mechanisms spoke, and when
        "seconds": time.time() - run_started,
    }


# ---------------------------------------------------------------- start here

# Stand-alone use, for one question. The flags are listed at the top of this file.
if __name__ == "__main__":
    args = sys.argv[1:]
    question = QUESTION
    if "--q" in args:
        question = args[args.index("--q") + 1]
    run(question,
        gloss="--gloss" in args,
        restate="--restate" in args,
        use_grain="--no-grain" not in args,
        use_hardcoded="--no-hardcoded" not in args,
        use_memory="--memory" in args,
        use_selfcheck="--selfcheck" in args,
        schema="--schema" in args,
        use_criteria="--criteria" in args,
        fake="--fake" in args)
