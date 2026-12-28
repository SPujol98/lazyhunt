"""Is an offer an internship? (owner request 2026-12-23: a 🎓 card marker).

Deterministic, no LLM. The title is enough when it names the position
(intern, internship, trainee, prácticas, becario/a). The description only
counts with an unambiguous phrase: a bare "prácticas" there is usually "buenas
prácticas" (best practices), and "interns" may just be people the hire mentors.
"""

import re
from typing import Final

_TITLE: Final = re.compile(
    r"\b(?:interns?|internships?|trainees?|pr[aá]cticas|becari[oa]s?|becari[oa]/[oa])\b",
    re.IGNORECASE,
)
_TEXT: Final = re.compile(
    r"\b(?:convenio de pr[aá]cticas|pr[aá]cticas (?:extra)?curriculares"
    r"|beca de pr[aá]cticas|internship (?:program(?:me)?|position|role)"
    r"|(?:paid|unpaid|summer) internship)\b",
    re.IGNORECASE,
)


def is_internship(title: str | None, text: str | None) -> bool:
    """True when the offer is an internship (title word or a clear phrase)."""
    return bool(_TITLE.search(title or "") or _TEXT.search(text or ""))


__all__ = ["is_internship"]
