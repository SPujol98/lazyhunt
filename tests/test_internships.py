"""Internships: suggested searches for junior profiles and a 🎓 card marker.

Owner, 2026-12-23: "Que tambien mire internship y practicas (en los 2
idiomas) y Software Engineer [...] y si es de este tipo, salga un aviso de
otro color o algo asi en Telegram para saber yo que es una practicas".
"""

import asyncio
from pathlib import Path

import pytest

from cva.claimsdb import Claim, ClaimsDB
from cva.fetch import FetchResponse
from cva.match.internship import is_internship
from cva.suggest import DEFAULT_PROFILE_TARGETS, suggest_searches
from tests.test_auto_triage import (
    JSONLD_BODY,
    OFFER_URL,
    FakeFetcher,
    FakeLlmClient,
    _bridged,
    _extraction,
    _RecordingNotify,
)

MARKER = "🎓 Prácticas / internship"


# --- detection --------------------------------------------------------------------


@pytest.mark.parametrize(
    "title",
    [
        "Backend Engineering Intern",
        "Software Engineer Internship 2027",
        "Prácticas Desarrollador Python",
        "Practicas en desarrollo de software",
        "Becario/a de Inteligencia Artificial",
        "Becaria IA",
        "Data Engineer Trainee",
        "AI Engineering Interns",
    ],
)
def test_internship_titles_are_detected(title: str) -> None:
    assert is_internship(title, "")


@pytest.mark.parametrize(
    "text",
    [
        "Ofrecemos convenio de prácticas con tu universidad.",
        "Prácticas curriculares de 6 meses.",
        "This is a paid internship programme for students.",
    ],
)
def test_internship_descriptions_are_detected(text: str) -> None:
    assert is_internship("Backend Developer", text)


@pytest.mark.parametrize(
    ("title", "text"),
    [
        ("Internal Tools Engineer", ""),
        ("International Backend Developer", ""),
        ("Backend Developer", "Seguimos buenas prácticas de código y revisión."),
        ("Python Developer", "Best practices, code reviews and CI."),
        ("Senior Engineer", "You will mentor our interns."),
    ],
)
def test_regular_offers_are_not_internships(title: str, text: str) -> None:
    assert not is_internship(title, text)


# --- the card ------------------------------------------------------------------------


def _card(tmp_path: Path, title: str) -> str:
    extraction = _extraction().model_copy(update={"title": title})
    body = JSONLD_BODY.replace('"title": "AI Engineer"', f'"title": "{title}"')
    service, _repo, offer_id = _bridged(
        tmp_path,
        FakeLlmClient(extraction),
        FakeFetcher(FetchResponse(200, body, OFFER_URL)),
    )
    notify = _RecordingNotify()
    asyncio.run(
        service.analyze_new_bridge_job(
            offer_id,
            url=OFFER_URL,
            title=title,
            company="Acme",
            notify=notify,
            min_score=0,
        )
    )
    assert len(notify.calls) == 1
    return str(notify.calls[0][0])


def test_an_internship_card_starts_with_the_cap_and_says_so(tmp_path: Path) -> None:
    lines = _card(tmp_path, "AI Engineering Intern").split("\n")
    assert lines[0].startswith("🎓 ")
    assert lines[1] == OFFER_URL or lines[1].startswith("https://")
    assert lines[2] == MARKER


def test_a_regular_card_has_no_cap(tmp_path: Path) -> None:
    text = _card(tmp_path, "AI Engineer")
    assert "🎓" not in text
    assert text.startswith("📊 ")


# --- suggested searches --------------------------------------------------------------


def _db() -> ClaimsDB:
    claims = [
        Claim(id="skill-python", text="Python", category="skill", tags=["python"])
    ]
    return ClaimsDB(claims=claims, by_id={c.id: c for c in claims})


def _keywords(level: str | None) -> list[tuple[str, str]]:
    return [
        (s.keywords, s.filter_profile)
        for s in suggest_searches(_db(), DEFAULT_PROFILE_TARGETS, level=level)
    ]


@pytest.mark.parametrize("level", [None, "junior"])
def test_junior_profiles_get_internship_searches_in_both_languages(
    level: str | None,
) -> None:
    found = _keywords(level)
    for family, role in (("ai", "AI Engineer"), ("backend", "Backend Developer")):
        assert (f"{role} internship", family) in found
        assert (f"prácticas {role}", family) in found


@pytest.mark.parametrize("level", ["mid", "senior"])
def test_mid_and_senior_profiles_get_no_internship_searches(level: str) -> None:
    found = " ".join(k for k, _ in _keywords(level))
    assert "internship" not in found and "prácticas" not in found


def test_software_engineer_is_a_default_backend_search() -> None:
    assert ("Software Engineer", "backend") in _keywords(None)


def test_internship_searches_do_not_use_the_title_filter() -> None:
    out = suggest_searches(_db(), DEFAULT_PROFILE_TARGETS, level="junior")
    internship = [
        s for s in out if "internship" in s.keywords or "prácticas" in s.keywords
    ]
    assert internship and {s.title_filter for s in internship} == {"off"}
