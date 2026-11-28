"""Re-analyse after ``/setup``: a profile change offers to re-score recent offers.

Driven through the bot's public handlers (the :class:`Driver` of
``tests/test_onboarding.py`` and ``bot.callback_router``) on a copy of the demo
profile, in hybrid mode with a fake LLM whose judge scores higher once the
profile names the new skill (the claims digest is in the judge's prompt).
"""

import asyncio
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import bot
from cva.config import Settings
from cva.i18n import Lang, t
from cva.match import OfferExtraction, Requirement
from cva.match.judge import OfferJudgment, Wall
from cva.service import JobService
from cva.tracker import OfferInput
from tests.test_bot import FakeQuery, FakeUpdate
from tests.test_onboarding import (
    Driver,
    _answer_everything,
    _full_app,
)
from tests.test_onboarding_sections import _start

NEW_SKILL = "Svelte"


class ProfileAwareLlm:
    """Extraction: one Python requirement. Judge: 27 until the claims digest
    (system prompt) names :data:`NEW_SKILL`; then by the offer's marker:
    ``GRAY`` 60, ``WALL`` 85 with a hard wall, anything else 80. ``ALREADY``
    offers score 80 with any profile (they already had their card);
    ``HIGHER`` ones 80, then 90 with the new profile."""

    def __init__(self) -> None:
        self.model = "fake"
        self.judge_calls = 0

    async def json_completion(
        self, system: str, user: str, schema: type[Any], model: str | None = None
    ) -> Any:
        if schema is OfferExtraction:
            return OfferExtraction(
                title="Developer",
                company="Acme",
                requirements=[
                    Requirement(
                        name="Python",
                        category="skill",
                        must_have=True,
                        evidence="Python",
                    )
                ],
                keywords=["Python"],
            )
        self.judge_calls += 1
        walls: list[Wall] = []
        if "ALREADY" in user:
            score = 80
        elif "HIGHER" in user:
            score = 90 if NEW_SKILL in system else 80
        elif NEW_SKILL not in system:
            score = 27
        elif "GRAY" in user:
            score = 60
        elif "WALL" in user:
            score, walls = 85, [Wall(text="Onsite in Tokyo only", hard=True)]
        else:
            score = 80
        return OfferJudgment(
            score=score,
            verdict="apply",
            core_role="Full-stack developer",
            walls=walls,
            cv_base="AI_EN",
            rationale="Fake judgment.",
        )


Ctx = tuple[Driver, Path, JobService, ProfileAwareLlm]


def _app(
    tmp_path: Path,
    clean_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
    lang: Lang = "en",
) -> Ctx:
    def settings(**over: object) -> Settings:
        return clean_settings(match_mode="hybrid", notify_gray_zone=10, **over)

    d, profile, _config, service = _full_app(tmp_path, settings, monkeypatch, lang)
    llm = ProfileAwareLlm()
    service._llm = llm  # type: ignore[assignment]  # offline LLM seam
    d.start()
    _answer_everything(d, lang)
    d.press("confirm")  # the first full setup: no offers yet, no prompt
    return d, profile, service, llm


@pytest.fixture
def app(
    tmp_path: Path,
    clean_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> Ctx:
    return _app(tmp_path, clean_settings, monkeypatch)


def _offer(service: JobService, n: int, text: str, *, analyse: bool = True) -> int:
    offer_id = service._repo.upsert_offer(
        OfferInput(
            title=f"Junior full-stack developer {n}",
            company=f"Company {n}",
            url=f"https://www.linkedin.com/jobs/view/90000{n}/",
            text=f"Junior full-stack developer. Python and web. {text} " * 3,
            source="bridge-inline",
            profile="ai",
        )
    )
    if analyse:
        asyncio.run(service.analyze(offer_id))
    return offer_id


def _age(tmp_path: Path, offer_id: int, days: int) -> None:
    old = (datetime.now(UTC).date() - timedelta(days=days)).isoformat()
    with sqlite3.connect(tmp_path / "app.db") as conn:
        conn.execute(
            "UPDATE offers SET fecha_alta = ?, fecha_update = ? WHERE id = ?",
            (old, old, offer_id),
        )


def _setup_skills(d: Driver, skills: str) -> None:
    """``/setup background`` keeping everything but the skills answer."""
    _start(d, "/setup background")
    d.press("done")
    d.press("go:native")
    d.press("go:C1")
    assert d.step == "skills"
    if skills == "keep":
        d.press("keep")
    else:
        d.text(skills)
    d.press("go:3-5")
    d.press("keep")  # last role
    d.press("keep")  # company
    d.press("keep")  # education
    assert d.step == "summary"
    d.press("confirm")


def _press(d: Driver, data: str) -> FakeQuery:
    query = FakeQuery(data)
    asyncio.run(bot.callback_router(FakeUpdate(query=query), d.context))
    return query


def _press_and_wait(d: Driver, data: str) -> FakeQuery:
    """Press, then wait for the background re-analysis it started (if any)."""
    query = FakeQuery(data)

    async def go() -> None:
        await bot.callback_router(FakeUpdate(query=query), d.context)
        task = d.context.bot_data.get(bot._REANALYSE_TASK_KEY)
        if task is not None:
            await task

    asyncio.run(go())
    return query


def _buttons(markup: Any) -> list[tuple[str, str]]:
    return [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]


# --- S1: the prompt after a profile change ------------------------------------------


def test_a_profile_change_offers_to_reanalyse_the_recent_analysed_offers(
    app: Ctx, tmp_path: Path
) -> None:
    d, _profile, service, _llm = app
    recent = [_offer(service, 1, "one"), _offer(service, 2, "two")]
    sent = _offer(service, 3, "three")
    service._repo.set_estado(sent, "enviada")
    old = _offer(service, 4, "four")
    _age(tmp_path, old, 20)
    discarded = _offer(service, 5, "five")
    service.discard(discarded)
    _offer(service, 6, "six", analyse=False)  # never analysed
    assert all(service._repo.get_offer(i).estado == "analizada" for i in recent)

    _setup_skills(d, f"Python, SQL, {NEW_SKILL}")

    assert d.replies[-2].startswith(t("onboarding.saved", "en"))
    assert d.replies[-1] == (
        "Your profile changed. Re-analyse the 2 offers from the last 14 days with it?"
    )
    assert _buttons(d.markup) == [
        ("🔄 Re-analyse 2", "rea:go"),
        ("Not now", "rea:no"),
    ]


def test_the_prompt_is_in_spanish_too(
    tmp_path: Path,
    clean_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    d, _profile, service, _llm = _app(tmp_path, clean_settings, monkeypatch, "es")
    _offer(service, 1, "one")
    _setup_skills(d, f"Python, SQL, {NEW_SKILL}")
    assert d.replies[-1] == (
        "Tu perfil ha cambiado. ¿Vuelvo a analizar con él las 1 ofertas de los "
        "últimos 14 días?"
    )
    assert _buttons(d.markup) == [
        ("🔄 Reanalizar 1", "rea:go"),
        ("Ahora no", "rea:no"),
    ]


def test_setup_without_changes_sends_no_prompt(app: Ctx) -> None:
    d, _profile, service, _llm = app
    _offer(service, 1, "one")
    _setup_skills(d, "keep")
    assert d.replies[-1].startswith(t("onboarding.saved", "en"))
    assert d.markup is None


def test_no_recent_analysed_offer_sends_no_prompt(app: Ctx) -> None:
    d, _profile, service, _llm = app
    sent = _offer(service, 1, "one")
    service._repo.set_estado(sent, "enviada")
    _setup_skills(d, f"Python, SQL, {NEW_SKILL}")
    assert d.replies[-1].startswith(t("onboarding.saved", "en"))
    assert d.markup is None


# --- S2: the re-analysis --------------------------------------------------------------


def test_reanalyse_sends_cards_only_for_offers_that_now_reach_the_threshold(
    app: Ctx,
) -> None:
    d, _profile, service, _llm = app
    fits = _offer(service, 1, "React frontend")
    gray = _offer(service, 2, "GRAY")
    walled = _offer(service, 3, "WALL")
    already = _offer(service, 4, "ALREADY")
    for offer_id in (fits, gray, walled):
        match = service._repo.latest_match(offer_id)
        assert match is not None and match.score == 27
    _setup_skills(d, f"Python, SQL, {NEW_SKILL}")

    query = _press_and_wait(d, "rea:go")

    replies = query.message.replies
    assert replies[0] == "Re-analysing 4 offers…"
    assert replies[-1] == "Done: 1 now reach your threshold"
    cards = replies[1:-1]
    assert len(cards) == 1  # no gray card, no walled card, no repeat card
    assert f"#{fits}" in cards[0] or "Company 1" in cards[0]
    card = service._repo.get_card(fits)
    assert card is not None and card.text == cards[0]
    # Scores updated, states kept, nothing deleted.
    scores = {i: service._repo.latest_match(i) for i in (fits, gray, walled, already)}
    assert {i: m.score for i, m in scores.items() if m is not None} == {
        fits: 80,
        gray: 60,
        walled: 85,
        already: 80,
    }
    for offer_id in (fits, gray, walled, already):
        assert service._repo.get_offer(offer_id).estado == "analizada"
    assert query.edited_markups[-1] is None  # the prompt's buttons are gone


def test_the_new_card_is_the_normal_match_card(app: Ctx) -> None:
    d, _profile, service, _llm = app
    fits = _offer(service, 1, "React frontend")
    _setup_skills(d, f"Python, SQL, {NEW_SKILL}")
    query = _press_and_wait(d, "rea:go")
    card = query.message.replies[1]
    rescued: list[tuple[str, Any]] = []

    async def notify(text: str, keyboard: Any) -> None:
        rescued.append((text, keyboard))

    asyncio.run(service.rescue_offer(fits, notify))  # the same builder
    assert rescued[0][0] == card
    assert rescued[0][1].to_dict() == query.message.markups[1].to_dict()


def test_a_second_press_while_running_answers_already_running(app: Ctx) -> None:
    d, _profile, service, llm = app
    _offer(service, 1, "React frontend")
    _offer(service, 2, "Other")
    _setup_skills(d, f"Python, SQL, {NEW_SKILL}")
    calls_before = llm.judge_calls
    first, second = FakeQuery("rea:go"), FakeQuery("rea:go")

    async def go() -> None:
        await bot.callback_router(FakeUpdate(query=first), d.context)
        await bot.callback_router(FakeUpdate(query=second), d.context)
        await d.context.bot_data[bot._REANALYSE_TASK_KEY]

    asyncio.run(go())
    assert second.message.replies == ["A re-analysis is already running."]
    assert first.message.replies[-1] == "Done: 2 now reach your threshold"
    assert llm.judge_calls - calls_before == 2  # each offer judged once


def test_paused_analysis_refuses_clearly_and_keeps_the_button(app: Ctx) -> None:
    d, _profile, service, llm = app
    _offer(service, 1, "React frontend")
    _setup_skills(d, f"Python, SQL, {NEW_SKILL}")
    service.set_paused(True)
    calls_before = llm.judge_calls
    query = _press_and_wait(d, "rea:go")
    assert query.message.replies == [
        (
            "Analysis is paused right now. Resume it with /resume and press the "
            "button again."
        )
    ]
    assert llm.judge_calls == calls_before
    assert query.edited_markups == []  # the button stays for later


def test_not_now_removes_the_buttons_and_changes_nothing(app: Ctx) -> None:
    d, _profile, service, llm = app
    offer_id = _offer(service, 1, "React frontend")
    _setup_skills(d, f"Python, SQL, {NEW_SKILL}")
    calls_before = llm.judge_calls
    query = _press(d, "rea:no")
    assert query.edited_markups == [None]
    assert query.message.replies == []
    assert llm.judge_calls == calls_before
    match = service._repo.latest_match(offer_id)
    assert match is not None and match.score == 27


# --- S3: stale buttons, window recomputed at press time ------------------------------


def test_an_old_button_recomputes_the_window_at_press_time(
    app: Ctx, tmp_path: Path
) -> None:
    d, _profile, service, _llm = app
    keep = _offer(service, 1, "React frontend")
    aged = _offer(service, 2, "Other")
    _setup_skills(d, f"Python, SQL, {NEW_SKILL}")
    assert _buttons(d.markup)[0][0] == "🔄 Re-analyse 2"
    _age(tmp_path, aged, 15)  # time passed: it left the 14-day window
    query = _press_and_wait(d, "rea:go")
    assert query.message.replies[0] == "Re-analysing 1 offers…"
    assert query.message.replies[-1] == "Done: 1 now reach your threshold"
    aged_match = service._repo.latest_match(aged)
    keep_match = service._repo.latest_match(keep)
    assert aged_match is not None and aged_match.score == 27
    assert keep_match is not None and keep_match.score == 80


def test_a_button_with_nothing_left_says_so(app: Ctx) -> None:
    d, _profile, service, _llm = app
    offer_id = _offer(service, 1, "React frontend")
    _setup_skills(d, f"Python, SQL, {NEW_SKILL}")
    service._repo.set_estado(offer_id, "enviada")
    query = _press_and_wait(d, "rea:go")
    assert query.message.replies == ["No recent analysed offers to re-analyse."]


def test_a_fresh_service_after_restart_runs_an_old_button_once(
    app: Ctx,
) -> None:
    d, _profile, service, llm = app
    _offer(service, 1, "React frontend")
    _setup_skills(d, f"Python, SQL, {NEW_SKILL}")
    d.context.bot_data.pop(bot._REANALYSE_TASK_KEY, None)  # restart: no task
    calls_before = llm.judge_calls
    query = _press_and_wait(d, "rea:go")
    assert query.message.replies[-1] == "Done: 1 now reach your threshold"
    assert llm.judge_calls - calls_before == 1


def test_pausing_mid_run_stops_before_the_next_offer(app: Ctx) -> None:
    d, _profile, service, llm = app
    first = _offer(service, 1, "React frontend")
    second = _offer(service, 2, "Other")
    _setup_skills(d, f"Python, SQL, {NEW_SKILL}")
    ids = service.claim_reanalysis()
    assert ids == [first, second]
    calls_before = llm.judge_calls
    paces: list[float] = []

    async def pause_during_the_wait(seconds: float) -> None:
        paces.append(seconds)
        service.set_paused(True)  # /pausa while waiting for the next offer

    sent: list[str] = []

    async def notify(text: str, keyboard: Any) -> None:
        sent.append(text)

    result = asyncio.run(
        service.reanalyse(ids, notify, pace_seconds=45, sleep_fn=pause_during_the_wait)
    )
    assert paces == [45]
    assert result.stopped == "paused" and (result.done, result.total) == (1, 2)
    assert result.new_matches == 1 and len(sent) == 1
    assert llm.judge_calls - calls_before == 1
    second_match = service._repo.latest_match(second)
    assert second_match is not None and second_match.score == 27
    assert not service.reanalysis_running  # released: a later press can run


@pytest.mark.parametrize(
    "change",
    ["discard", "enviada", "preparada"],
)
def test_an_owner_state_change_during_the_run_is_never_undone(
    app: Ctx, change: str
) -> None:
    d, _profile, service, llm = app
    first = _offer(service, 1, "React frontend")
    second = _offer(service, 2, "Other")
    _setup_skills(d, f"Python, SQL, {NEW_SKILL}")
    ids = service.claim_reanalysis()
    assert ids == [first, second]
    calls_before = llm.judge_calls

    async def owner_acts_during_the_wait(_seconds: float) -> None:
        if change == "discard":
            service.discard(second)
        else:
            service._repo.set_estado(second, change)

    sent: list[str] = []

    async def notify(text: str, keyboard: Any) -> None:
        sent.append(text)

    result = asyncio.run(
        service.reanalyse(
            ids, notify, pace_seconds=45, sleep_fn=owner_acts_during_the_wait
        )
    )
    expected = "descartada" if change == "discard" else change
    assert service._repo.get_offer(second).estado == expected
    assert llm.judge_calls - calls_before == 1  # the changed offer is skipped
    assert len(sent) == 1 and result.new_matches == 1  # only the first offer
    match = service._repo.latest_match(second)
    assert match is not None and match.score == 27


def test_an_offer_that_already_had_its_card_never_gets_a_second_one(
    app: Ctx, tmp_path: Path
) -> None:
    d, _profile, service, _llm = app
    higher = _offer(service, 1, "HIGHER")  # 80 >= 65: it had its card
    service.set_threshold(85, tmp_path / "config.local.toml")
    _setup_skills(d, f"Python, SQL, {NEW_SKILL}")
    query = _press_and_wait(d, "rea:go")
    assert query.message.replies == [
        "Re-analysing 1 offers…",
        "Done: 0 now reach your threshold",
    ]
    match = service._repo.latest_match(higher)
    assert match is not None and match.score == 90  # re-scored, no second card
