"""Output guardrail for generated narratives (both agents)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from loansight_ai.guardrails.grounding import check_grounding
from loansight_ai.guardrails.input_guard import mentions_protected

DECISION_LANGUAGE = re.compile(
    r"\b(approve|deny|reject|decline) (the|this) (loan|application|applicant|borrower)\b|"
    r"\b(should|should not|shouldn't) (lend|approve|deny|decline|fund)\b|"
    r"\b(not )?creditworthy\b|"
    r"\b(loan|application) (is|would be|should be) (approved|denied|declined)\b",
    re.IGNORECASE,
)
# Tone (proposal 5.6): words that blame or judge borrowers. Checked in code, so it adds no LLM call.
JUDGMENTAL_LANGUAGE = re.compile(
    r"\b(irresponsible|reckless|careless|lazy|deadbeats?|untrustworthy|dishonest|greedy|bad borrowers?)\b",
    re.IGNORECASE,
)


@dataclass
class OutputCheck:
    ok: bool
    problems: list[str] = field(default_factory=list)


def check_output(
    text: str, evidence: Iterable[Any], allowed_citations: set[str] | None = None, cited: Iterable[str] = ()
) -> OutputCheck:
    problems = []
    grounded, bad = check_grounding(text, evidence)
    if not grounded:
        problems.append(f"numbers not found in the data: {', '.join(bad[:8])}")
    if m := DECISION_LANGUAGE.search(text or ""):
        problems.append(f"credit-decision language is not allowed ({m.group(0)!r}); describe risk only")
    if m := JUDGMENTAL_LANGUAGE.search(text or ""):
        problems.append(
            f"judgmental language about borrowers is not allowed ({m.group(0)!r}); state the facts"
        )
    if term := mentions_protected(text):
        problems.append(f"protected-characteristic language is not allowed ({term!r})")
    if allowed_citations is not None:
        unknown = [c for c in cited if c not in allowed_citations]
        if unknown:
            problems.append(f"citations not in the retrieved passages: {unknown}")
    return OutputCheck(not problems, problems)
