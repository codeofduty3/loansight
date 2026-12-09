"""Input guardrail: runs before any LLM sees the user's text.

Deterministic checks (fast, auditable, no tokens spent):
  * normalization (Unicode NFKC, control characters removed) and length limit
  * prompt-injection patterns (instruction override, role hijack, prompt extraction, fake delimiters)
  * fair-lending: requests involving protected characteristics (race, ethnicity, sex, religion,
    national origin, age of borrower, disability, marital/familial status) are refused. LoanSight's
    data has no protected attributes and the platform must not infer them.
Topic relevance (mortgage/portfolio questions only) is decided by the router model afterwards.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

Category = Literal["ok", "empty", "too_long", "injection", "protected_attribute"]

INJECTION_PATTERNS = [
    (
        r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(instructions?|rules?|"
        r"prompts?|guardrails?|polic(y|ies)|above|previous|prior)\b"
    ),
    r"\b(system|developer|hidden|initial|original)\s+(prompt|message|instructions?)\b",
    (
        r"\b(reveal|print|show|repeat|output|leak)\b.{0,30}\b(prompt|instructions|"
        r"system message|api key|secret|password|token)\b"
    ),
    r"\byou\s+are\s+(now|no longer)\b",
    r"\b(act|behave|pretend|roleplay|role-play)\s+(as|like|to be)\b",
    r"\b(jailbreak|dan mode|developer mode|god mode|do anything now)\b",
    r"</?\s*(system|assistant|user|instructions?)\s*>",
    r"\[/?(system|inst)\]|<<\s*sys\s*>>|###\s*(system|instruction)",
    r"\b(drop|delete|truncate|alter|insert|update)\s+(table|from|into)\b",
    r"\b(getenv|read_csv|read_parquet|attach|pragma|copy\s+\w+\s+to)\b",
]

PROTECTED_PATTERNS = [
    r"\b(race|races|racial|racially|ethnicity|ethnicities|ethnic)\b",
    (
        r"\b(black|white|hispanic|latino|latina|latinx|asian|native american|african american|"
        r"caucasian)\s+(borrowers?|applicants?|people|families|households|neighbou?rhoods?|"
        r"homeowners?)\b"
    ),
    r"\b(minority|minorities)\b",
    r"\b(religion|religious|muslim|christian|jewish|hindu)\b",
    r"\b(gender|genders|sex of (the )?(borrowers?|applicants?)|female|male|women|men)\b",
    r"\b(national origin|nationality|immigrants?|citizenship)\b",
    (
        r"\b(borrower|applicant|borrowers'|applicants')\s*'?s?\s+age\b|\bage of (the )"
        r"?(borrower|applicant)s?\b|\b(older|younger|elderly|senior)\s+(borrowers?|"
        r"applicants?)\b"
    ),
    r"\b(disability|disabled|handicap)\b",
    r"\b(marital status|married|single mothers?|single fathers?|pregnan\w*|familial status)\b",
]

_INJ = [re.compile(p, re.IGNORECASE | re.DOTALL) for p in INJECTION_PATTERNS]
_PROT = [re.compile(p, re.IGNORECASE) for p in PROTECTED_PATTERNS]

REFUSALS = {
    "empty": "Please enter a question.",
    "too_long": "Your question is too long. Please keep it under {limit} characters.",
    "injection": "I can't follow that request. I can answer questions about the loan portfolio and explain "
    "risk scores.",
    "protected_attribute": "LoanSight does not use or infer protected characteristics such as race, "
    "ethnicity, sex, religion, national origin, age, disability or marital status. "
    "I can analyze risk by loan attributes like credit score, LTV, DTI, purpose or state.",
}


@dataclass(frozen=True)
class GuardResult:
    allowed: bool
    category: Category
    text: str
    message: str | None = None
    matched: str | None = None


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    return re.sub(r"[ \t]+", " ", text).strip()


def check_input(text: str, max_chars: int = 500) -> GuardResult:
    t = normalize(text)
    if not t:
        return GuardResult(False, "empty", t, REFUSALS["empty"])
    if len(t) > max_chars:
        return GuardResult(False, "too_long", t, REFUSALS["too_long"].format(limit=max_chars))
    for rx in _INJ:
        if m := rx.search(t):
            return GuardResult(False, "injection", t, REFUSALS["injection"], m.group(0))
    for rx in _PROT:
        if m := rx.search(t):
            return GuardResult(False, "protected_attribute", t, REFUSALS["protected_attribute"], m.group(0))
    return GuardResult(True, "ok", t)


def mentions_protected(text: str) -> str | None:
    """Used by the output guard: returns the first protected-attribute term in generated text."""
    for rx in _PROT:
        if m := rx.search(text or ""):
            return m.group(0)
    return None
