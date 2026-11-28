"""A judge hard wall gates the automatic card like a deterministic wall.

In hybrid mode the judge may report a hard wall of its own; ``derive_verdict``
then forces ``discard`` but keeps the score. Such an offer must never reach
Telegram as a match card with a high score: the bridge treats it as walled
(no card, the reason kept) and the panel lists it under the walled offers.
Zero network, fake LLM only.
"""

import asyncio
from pathlib import Path
from typing import Any

from cva.match.judge import FitItem, OfferJudgment, Wall
from tests.test_judge_retry import OFFER_TEXT, OFFER_URL, _Notify, _setup

WALL = "Pide 5 años de experiencia mínima"


def _walled_judgment(score: int) -> OfferJudgment:
    return OfferJudgment(
        score=score,
        verdict="apply",  # the model's own field: overwritten by derive_verdict
        core_role="AI Engineer",
        fit=[FitItem(requirement="Python", claim_ids=["skill-python"])],
        walls=[Wall(text=WALL, hard=True)],
        gaps=[],
        cv_base="AI_ES",
        tailoring_hints=[],
        rationale="Encaja, pero pide más experiencia.",
    )


def _run(service: Any, offer_id: int, notify: _Notify, *, min_score: int) -> Any:
    return asyncio.run(
        service.analyze_new_bridge_job(
            offer_id,
            url=OFFER_URL,
            title="AI Engineer",
            company="Acme",
            notify=notify,
            min_score=min_score,
            text=OFFER_TEXT,
        )
    )


def test_judge_hard_wall_above_the_gate_sends_no_card(tmp_path: Path) -> None:
    service, repo, offer_id, _llm, _clock = _setup(tmp_path, [_walled_judgment(74)])
    notify = _Notify()

    outcome = _run(service, offer_id, notify, min_score=55)

    assert notify.calls == []
    assert outcome.zone == "walled"
    assert outcome.reason == WALL
    assert outcome.score == 74
    judge = repo.latest_judge_result(offer_id)
    assert judge is not None and judge.verdict == "discard"
    assert repo.get_offer(offer_id).estado == "analizada"


def test_judge_hard_wall_offer_is_listed_as_walled_in_the_panel(
    tmp_path: Path,
) -> None:
    service, _repo, offer_id, _llm, _clock = _setup(tmp_path, [_walled_judgment(74)])
    _run(service, offer_id, _Notify(), min_score=55)

    items = {d.offer_id: d for d in service.panel_discarded()}

    assert items[offer_id].kind == "walled"
    assert items[offer_id].reason == WALL


def test_match_without_hard_wall_still_gets_its_card(tmp_path: Path) -> None:
    clean = _walled_judgment(74).model_copy(update={"walls": []})
    service, _repo, offer_id, _llm, _clock = _setup(tmp_path, [clean])
    notify = _Notify()

    outcome = _run(service, offer_id, notify, min_score=55)

    assert outcome.zone == "above"
    assert len(notify.calls) == 1 and "74" in notify.calls[0][0]


def test_soft_wall_match_still_gets_its_card(tmp_path: Path) -> None:
    soft = _walled_judgment(74).model_copy(
        update={"walls": [Wall(text="Híbrido lejos", hard=False)]}
    )
    service, _repo, offer_id, _llm, _clock = _setup(tmp_path, [soft])
    notify = _Notify()

    outcome = _run(service, offer_id, notify, min_score=55)

    assert outcome.zone == "above"
    assert len(notify.calls) == 1
