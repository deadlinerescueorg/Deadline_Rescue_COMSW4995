"""Labeled retrieval queries.

LABELS WERE WRITTEN BEFORE ANY RETRIEVAL WAS RUN ON THEM. This file and
``fixtures.py`` were committed before the runner existed, and no label has been
edited in response to a result. A label records what a student means, not what
the keyword search happens to return.

Each query belongs to one workspace and one ``surface``:

* ``tasks``: sent to ``intake.api.search_tasks``; ``gold`` lists the task keys
  that should come back.
* ``decisions``: sent to ``AgentStore.search_decisions`` the way
  ``agent/loop.py`` does (the raw student message); ``gold`` lists decision keys.

A ``negative`` query has an empty ``gold``: the right behaviour is to return
nothing. For queries with several gold keys the order is not significant.
"""

from dataclasses import dataclass
from typing import Literal

QueryType = Literal[
    "exact", "paraphrase", "course_only", "typo", "abbreviation", "decision", "negative"
]
Surface = Literal["tasks", "decisions"]

QUERY_TYPES: tuple[QueryType, ...] = (
    "exact",
    "paraphrase",
    "course_only",
    "typo",
    "abbreviation",
    "decision",
    "negative",
)


@dataclass(frozen=True)
class Query:
    """One student phrasing and the records it should find."""

    id: str
    workspace: str
    text: str
    type: QueryType
    surface: Surface
    gold: tuple[str, ...]


def _t(workspace: str, n: int, type_: QueryType, text: str, *gold: str) -> Query:
    """Build a task-surface query; gold keys omit the workspace prefix."""
    return Query(
        f"{workspace}-{n:02d}",
        workspace,
        text,
        type_,
        "tasks",
        tuple(f"{workspace}.{g}" for g in gold),
    )


def _d(workspace: str, n: int, type_: QueryType, text: str, *gold: str) -> Query:
    """Build a decision-surface query; gold keys omit the workspace prefix."""
    return Query(
        f"{workspace}-{n:02d}",
        workspace,
        text,
        type_,
        "decisions",
        tuple(f"{workspace}.{g}" for g in gold),
    )


QUERIES: tuple[Query, ...] = (
    # sam: OS, databases, statistics, writing
    _t("sam", 1, "exact", "Build a Shell", "os_proj"),
    _t("sam", 2, "exact", "Lab Report 4 indexing benchmark", "db_lab4"),
    _t("sam", 3, "exact", "Quiz 2 Hypothesis Testing", "st_quiz"),
    _t("sam", 4, "paraphrase", "the databases lab about indexes", "db_lab4"),
    _t("sam", 5, "paraphrase", "my shell assignment", "os_proj"),
    _t("sam", 6, "paraphrase", "the exam on scheduling and memory", "os_midterm"),
    _t("sam", 7, "course_only", "my stats homework", "st_hw1", "st_hw2", "st_hw3"),
    _t("sam", 8, "course_only", "OS homework", "os_hw1", "os_hw2"),
    _t("sam", 9, "typo", "Virtual Memory homework", "os_hw2"),
    _t("sam", 10, "typo", "Confidence intervals", "st_hw3"),
    _t("sam", 11, "abbreviation", "OS project", "os_proj"),
    _t("sam", 12, "abbreviation", "HW2 stats", "st_hw2"),
    _t("sam", 13, "abbreviation", "pset 1 for DB", "db_pset1"),
    _d("sam", 14, "decision", "what did I say about Thursday evenings", "thu"),
    _d("sam", 15, "decision", "when is the shell project due", "shell"),
    _d("sam", 16, "decision", "Sunday morning", "sun"),
    _t("sam", 17, "negative", "tax return deadline"),
    # priya: calculus, physics, chemistry
    _t("priya", 1, "exact", "Problem Set 4", "ca_ps4"),
    _t("priya", 2, "exact", "Problem Set 3", "ca_ps3", "ph_ps3"),
    _t("priya", 3, "exact", "Titration Lab Report", "ch_lab"),
    _t("priya", 4, "paraphrase", "the Taylor series paper", "ca_final"),
    _t("priya", 5, "paraphrase", "Faraday quiz", "ph_quiz"),
    _t("priya", 6, "paraphrase", "acid buffer assignment", "ch_hw5"),
    _t("priya", 7, "course_only", "my calc homework", "ca_ps3", "ca_ps4", "ca_ps5"),
    _t("priya", 8, "course_only", "physics labs", "ph_lab2", "ph_lab3"),
    _t("priya", 9, "typo", "Capacitors lab", "ph_lab2"),
    _t("priya", 10, "typo", "Equilibrium homework", "ch_hw4"),
    _t("priya", 11, "abbreviation", "pset 5", "ca_ps5"),
    _t("priya", 12, "abbreviation", "HW5 chem", "ch_hw5"),
    _t("priya", 13, "abbreviation", "prelab", "ch_prelab"),
    _d("priya", 14, "decision", "when did the professor move the midterm", "mid"),
    _d("priya", 15, "decision", "how long can I study at night", "cap"),
    _t("priya", 16, "negative", "Spanish oral presentation"),
    # marcus: economics, accounting, statistics
    _t("marcus", 1, "exact", "Case Study Enron", "ac_case"),
    _t("marcus", 2, "exact", "Cash Flow Statement", "ac_hw2"),
    _t("marcus", 3, "paraphrase", "the minimum wage paper", "ec_memo"),
    _t("marcus", 4, "paraphrase", "linear fit homework", "st_hw2"),
    _t("marcus", 5, "course_only", "my accounting homework", "ac_hw1", "ac_hw2"),
    _t("marcus", 6, "course_only", "econ problem sets", "ec_ps1", "ec_ps2"),
    _t("marcus", 7, "typo", "Minimum wage memo", "ec_memo"),
    _t("marcus", 8, "typo", "Regression homework", "st_hw2"),
    _t("marcus", 9, "abbreviation", "ps1 econ", "ec_ps1"),
    _t("marcus", 10, "abbreviation", "acct final", "ac_final"),
    _d("marcus", 11, "decision", "what about my job on Friday", "job"),
    _d("marcus", 12, "decision", "how long should work sessions be", "blocks"),
    _t("marcus", 13, "negative", "chemistry lab safety"),
    # lena: data structures, linear algebra, discrete math, programming
    _t("lena", 1, "exact", "Autocomplete", "ds_proj"),
    _t("lena", 2, "exact", "Binary Search Trees", "ds_hw3"),
    _t("lena", 3, "exact", "Lab 2 Makefiles", "ap_lab2"),
    _t("lena", 4, "paraphrase", "the proofs by induction homework", "dm_hw2"),
    _t("lena", 5, "paraphrase", "key value store project", "ap_proj"),
    _t("lena", 6, "paraphrase", "balanced tree implementation", "ds_hw3"),
    _t(
        "lena", 7, "course_only", "discrete math homework", "dm_hw1", "dm_hw2", "dm_hw3"
    ),
    _t("lena", 8, "typo", "Autocompelte project", "ds_proj"),
    _t("lena", 9, "typo", "Determinents quiz", "la_quiz"),
    _t("lena", 10, "abbreviation", "BST homework", "ds_hw3"),
    _t("lena", 11, "abbreviation", "DM final", "dm_final"),
    _t("lena", 12, "abbreviation", "pset 2 linear algebra", "la_ps2"),
    _d("lena", 13, "decision", "when are linear algebra psets due", "la_due"),
    _d("lena", 14, "decision", "late night restrictions", "late"),
    _t("lena", 15, "negative", "organic chemistry"),
    # omar: history, sociology, psychology
    _t("omar", 1, "exact", "Ethnography Paper", "so_paper"),
    _t("omar", 2, "exact", "Reading Response 3", "hi_reading", "so_resp"),
    _t("omar", 3, "paraphrase", "the WWI essay", "hi_essay1"),
    _t("omar", 4, "paraphrase", "psych memory quiz", "ps_quiz"),
    _t("omar", 5, "course_only", "history essays", "hi_essay1", "hi_essay2"),
    _t("omar", 6, "typo", "Ethnogrpahy paper", "so_paper"),
    _t("omar", 7, "typo", "Durkhiem reading", "so_resp"),
    _t("omar", 8, "abbreviation", "soc midterm", "so_midterm"),
    _t("omar", 9, "abbreviation", "hist final", "hi_exam"),
    _d("omar", 10, "decision", "when should I finish SONA credits", "credits"),
    _d(
        "omar",
        11,
        "decision",
        "what did I say about writing essays on weeknights",
        "weekend",
    ),
    _d("omar", 12, "negative", "what did I decide about my internship"),
    _t("omar", 13, "negative", "calculus derivative"),
)
