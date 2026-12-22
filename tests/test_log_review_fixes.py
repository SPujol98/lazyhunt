"""Fixes from the owner's bot log after v2.0.0-beta.13.

1. An analysis card longer than Telegram's 4096-character limit was rejected
   ("Message is too long"), so offers above the threshold never reached the
   owner. The card is now shortened to fit, dropping keyword-detail lines first.
2. Every deferred tracker write logged "tracker xlsx refresh recovered after an
   earlier failure", even when nothing had failed.
3. Started without network, the bot exited after one failed initialisation
   instead of waiting for the connection, as its own warning says it does.
"""

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import bot
from cva.config import Settings
from cva.fetch import FetchResponse
from cva.match import Requirement
from cva.notifier import fit_card, with_also_on
from tests.test_auto_triage import (
    JSONLD_BODY,
    OFFER_URL,
    FakeFetcher,
    FakeLlmClient,
    OfferExtraction,
    _bridged,
    _extraction,
    _RecordingNotify,
)
from tests.test_beta4_polish import TOKEN, _main_with_token_check
from tests.test_tracker_sync import _tracker_service

LIMIT = 4096


def _units(text: str) -> int:
    """Length as Telegram counts it (UTF-16 code units)."""
    return len(text.encode("utf-16-le")) // 2


def _long_extraction(n: int = 40) -> OfferExtraction:
    base = _extraction()
    extra = [
        Requirement(
            name=f"Requirement {i}",
            category="skill",
            must_have=i % 2 == 0,
            evidence=f"quote {i} " + "with a long literal passage from the offer " * 4,
        )
        for i in range(n)
    ]
    return base.model_copy(update={"requirements": [*base.requirements, *extra]})


def _body(extraction: OfferExtraction) -> str:
    """A JSON-LD page quoting every requirement's evidence (unquoted evidence
    is dropped by the analysis, so it would never reach the card)."""
    text = " ".join(r.evidence for r in extraction.requirements)
    return JSONLD_BODY.replace(
        "Imprescindible experiencia con Python y Kubernetes.", text
    )


def _send(tmp_path: Path, extraction: OfferExtraction) -> tuple[str, int]:
    service, _repo, offer_id = _bridged(
        tmp_path,
        FakeLlmClient(extraction),
        FakeFetcher(FetchResponse(200, _body(extraction), OFFER_URL)),
    )
    notify = _RecordingNotify()
    asyncio.run(
        service.analyze_new_bridge_job(
            offer_id,
            url=OFFER_URL,
            title="ML Engineer",
            company="Acme",
            notify=notify,
            min_score=0,
        )
    )
    assert len(notify.calls) == 1
    return notify.calls[0][0], offer_id


# --- 1. cards fit Telegram's limit -------------------------------------------


def test_a_card_over_the_limit_is_shortened_and_still_sent(tmp_path: Path) -> None:
    text, offer_id = _send(tmp_path, _long_extraction())
    assert _units(text) <= LIMIT
    assert f"#{offer_id}" in text.split("\n")[0]  # header kept
    assert "Python" in text  # first keyword lines kept
    assert "Requirement 39" not in text  # the last ones dropped
    assert "more requirements" in text or "requisitos más" in text


def test_a_card_within_the_limit_is_unchanged(tmp_path: Path) -> None:
    text, _offer_id = _send(tmp_path, _extraction())
    assert fit_card(text) == text
    assert "Python" in text and "Kubernetes" in text


def test_the_also_on_line_survives_shortening() -> None:
    keyword_lines = [f"✓ Skill {i} (must-have) — «{'x' * 120}»" for i in range(60)]
    text = "\n".join(["🎯 Offer #7 — score 80/100", "", *keyword_lines])
    text = with_also_on(text, ["InfoJobs", "Indeed"], lang="en")
    fitted = fit_card(text, lang="en")
    assert _units(fitted) <= LIMIT
    assert fitted.endswith("📍 Also on: InfoJobs, Indeed")
    assert fitted.startswith("🎯 Offer #7 — score 80/100")


def test_a_card_with_no_keyword_lines_is_cut_with_an_ellipsis() -> None:
    fitted = fit_card("a" * 5000)
    assert _units(fitted) <= LIMIT
    assert fitted.endswith("…")


# --- 2. no false "recovered" log line ----------------------------------------


def test_a_deferred_write_without_failure_logs_no_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    target = tmp_path / "synced" / "tracker.xlsx"
    service, _repo, _offer_id = _tracker_service(tmp_path, monkeypatch, target)
    service.enable_deferred_tracker_writes()
    service._tracker_dirty = True  # a mutation waiting for the debounce timer
    with caplog.at_level(logging.INFO, logger="cva.service"):
        assert asyncio.run(service.flush_tracker()) is None
    assert service.tracker_dirty is False
    assert target.exists()
    assert not any("recovered" in r.getMessage() for r in caplog.records)


# --- 3. no network at start: keep retrying -----------------------------------


def test_polling_keeps_retrying_the_first_connection(
    tmp_path: Path,
    clean_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from telegram.ext import Application

    settings = clean_settings(
        profile_dir=str(tmp_path / "me"), CVA_TELEGRAM_TOKEN=TOKEN
    )
    _main_with_token_check(monkeypatch, settings, "unreachable")
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(
        Application, "run_polling", lambda self, *a, **k: seen.append(k)
    )
    bot.main()
    assert [k.get("bootstrap_retries") for k in seen] == [-1]
