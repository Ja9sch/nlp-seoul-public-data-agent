# Natural-language query agent for Seoul public administrative data

Code for the paper "A Natural-Language Query Agent for Seoul Public Administrative Data: Design,
Evaluation, and Failure Analysis with Qwen3-4B" (course project, Natural Language Processing
(Capstone Design), Sogang University, Fall 2026).

The agent answers English questions about Korean public data (rent, parks, stations, population,
crime of Seoul). The data is in a SQLite database with Korean table content. A Qwen3 model served
with vLLM writes the SQL queries through four tools. The agent program executes them, runs a
self-criticism of the answer, and accepts or rejects it.

## Files

| File | Purpose |
|---|---|
| `agent4.py` | The final agent (tools, CALL/FINAL protocol, self-criticism, evidence computed from the data) |
| `tools.py` | The four tools: `list_tables`, `describe_table`, `sample_values`, `run_sql` |
| `system_B.txt` | System prompt |
| `evaluate.py` | Runs the agent on the questions and scores the answers against the reference queries |
| `questions.md`, `questions.py` | The 54 questions (17 development, 37 evaluation) with reference queries, and their parser |
| `verify_questions.py` | Runs every reference query against the database and writes `verification.md` |
| `check_gloss.py` | Checks every statement of the column notes (gloss) against the database |
| `build_all.py` | Builds `seoul.db` from the downloaded source files |
| `start_vllm.sh` | Starts the model server (written for the GPU server, adapt paths and GPU) |
| `env.example.sh` | Environment variables the code reads |
| `DATA_SOURCES.md` | Where the source files come from |

All files stay in one folder: the scripts import each other and read `system_B.txt` and
`questions.md` from their own folder.

## Setup

Python 3 with the packages in `requirements.txt` (`pip install -r requirements.txt`). The model
server for the reported runs used Python 3.10.17, vLLM 0.31.0 (CUDA 12.9 build), PyTorch 2.13.0 and
openai 3.57.0. Running the model needs a GPU and vLLM. Building the database, verifying the
questions and checking the gloss need neither.

## 1. Build the database

`seoul.db` is 1.8 GiB and is not in this repository. Download the files listed in `DATA_SOURCES.md` into a new folder `data/` next to `build_all.py`.
File names do not matter, because `build_all.py` identifies each file by its content. The park data
consists of one file per district (25 files).

    python build_all.py

The script writes `seoul.db` next to itself (or to the path in `SEOUL_DB`) and deletes an existing
file at that path. Expected row counts: `rent` 6,776,353; `rent_raw` 7,224,000; `park` 1,786;
`park_stat` 25; `station` 407; `population` 19,800; `crime` 1,800.

## 2. Check the questions and the gloss (no model needed)

    python verify_questions.py
    python check_gloss.py

## 3. Run the agent

Start the model server (see `start_vllm.sh`; the reported runs used Qwen3-4B, plus Qwen3-8B as a
second model), set the variables from `env.example.sh`, then run the configuration of the paper:

    python evaluate.py --set eval-full --mechanisms criteria,gloss,memory,schema --tag run1

`--set dev` runs the development questions. Results are written to `results/`. The settings of the
reported runs are temperature 0, seed 0, at most 20 turns, at most 2048 reply tokens and
`AGENT_TIMEOUT=300` (the code default without the variable is 900 seconds).

## Notes

- The runs are not exactly repeatable: two identical runs can differ on a few questions, as
  described in the paper.
- Run results, transcripts and the database are not included.
- The code was commented for submission. Besides the comments, only two small changes were made relative
  to the files that produced the reported results: the default agent in `evaluate.py` (`agent4`)
  and the paths in `build_all.py` (relative to the script instead of fixed Windows paths). A
  comparison of the syntax trees of the files, ignoring comments and docstrings, confirmed this.
