"""``/match``: show and change the notify gate from Telegram (only-matches S6).

``/match`` lists the gate per role family and the global value; ``/match <N>``
writes ``threshold`` to ``config.local.toml``; ``/match <family> <N>`` writes
``[families.<id>] threshold`` to the profile's ``preferences.toml``. Both
writers keep every other byte, and the new gate applies to the next bridged
offer at once. Zero network, fake LLM only.
"""

import asyncio
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import bot
from cva.claimsdb import load_claims
from cva.fetch import FetchResponse
from cva.match.extraction import ExtractionCache
from cva.match.scorer import load_synonyms
from cva.profile_paths import resolve_profile_paths
from cva.service import JobService
from cva.tracker import OfferInput, OfferRepository
from tests.test_bot import FakeContext, FakeMessage, FakeUpdate
from tests.test_service import (
    CANONICAL,
    CLAIMS_PATH,
    JSONLD_BODY,
    MASTERS_DIR,
    OFFER_URL,
    SYNONYMS_PATH,
    FakeFetcher,
    FakeLlmClient,
    _extraction_scored,
    _RecordingNotify,
)

LOCAL = (
    "# machine-local settings\n"
    'ui_language = "es"   # keep\n'
    "owner_telegram_id = 5\n"
    "\n"
    "[unused]\n"
    "x = 1\n"
)
PREFS = (
    "# my preferences\n"
    "[location]\n"
    'city = "Barcelona"  # home\n'
    "\n"
    "[families.ai]\n"
    'label = "IA"\n'
    "\n"
    "[families.backend]\n"
    'label = "Backend"\n'
    "threshold = 50  # laxer\n"
)


def _service(
    tmp_path: Path,
    *,
    score: int = 64,
    prefs: str | None = PREFS,
    profile: bool = True,
    **overrides: Any,
) -> JobService:
    profile_dir = tmp_path / "profile"
    profile_dir.mkdir(exist_ok=True)
    if prefs is not None:
        (profile_dir / "preferences.toml").write_text(prefs, encoding="utf-8")
    conn = sqlite3.connect(tmp_path / "app.db")
    db = load_claims(CLAIMS_PATH)
    return JobService(
        repo=OfferRepository(conn),
        llm=FakeLlmClient(_extraction_scored(score)),
        fetcher=FakeFetcher(FetchResponse(200, JSONLD_BODY, OFFER_URL)),
        db=db,
        syn=load_synonyms(SYNONYMS_PATH, db),
        cache=ExtractionCache(conn),
        threshold=65,
        masters_dir=MASTERS_DIR,
        gray_zone=0,
        **overrides,
        # Legacy paths (owner persona, demo claims) + the profile's preferences.
        profile_paths=replace(
            resolve_profile_paths(None),
            preferences=profile_dir / "preferences.toml" if profile else None,
        ),
    )


def _match(service: JobService, config: Path, *args: str) -> str:
    message = FakeMessage()
    context = FakeContext(service, args=list(args))
    context.bot_data[bot._CONFIG_PATH_KEY] = config
    context.bot_data[bot._LANG_KEY] = "en"
    asyncio.run(bot.match_command(FakeUpdate(message=message), context))
    (reply,) = message.replies
    return str(reply)


def _bridge_card(
    service: JobService, profile: str = "ai", min_score: int | None = None
) -> list[Any]:
    repo = service.repository
    offer_id = repo.upsert_offer(
        OfferInput(
            job_id="4459804598",
            title="ML Engineer",
            company="Acme",
            url=CANONICAL,
            text=f"bridge: Test\n{CANONICAL}",
            source="link",
            profile=profile,  # type: ignore[arg-type]
        )
    )
    notify = _RecordingNotify()
    asyncio.run(
        service.analyze_new_bridge_job(
            offer_id,
            url=CANONICAL,
            title="ML Engineer",
            company="Acme",
            notify=notify,
            min_score=min_score,  # Settings.notify_min_score, as the bridge passes it
        )
    )
    return notify.calls


def test_match_lists_the_gate_per_family_and_where_it_comes_from(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    reply = _match(service, tmp_path / "config.local.toml")
    lines = reply.splitlines()
    assert "Global: 65" in reply
    ai = next(i for i, line in enumerate(lines) if "IA: 65" in line)
    backend = next(i for i, line in enumerate(lines) if "Backend: 50" in line)
    assert ai < backend  # default family first
    assert "preferences.toml" in lines[backend]
    assert "global" in lines[ai].lower()
    assert "/match 60" in reply


def test_match_n_sets_the_global_gate_and_gates_the_next_offer(
    tmp_path: Path,
) -> None:
    config = tmp_path / "config.local.toml"
    config.write_text(LOCAL, encoding="utf-8")
    service = _service(tmp_path, score=64)

    reply = _match(service, config, "60")

    assert "65 → 60" in reply
    # The /setup writer's rule: a new top-level key goes before the first table.
    assert config.read_text(encoding="utf-8") == LOCAL.replace(
        "\n[unused]\n", "\nthreshold = 60\n[unused]\n"
    )
    cards = _bridge_card(service)  # 64 ≥ 60: a match now, no restart
    assert len(cards) == 1 and "64" in cards[0][0]


def test_match_n_creates_config_local_when_missing(tmp_path: Path) -> None:
    config = tmp_path / "config.local.toml"
    service = _service(tmp_path)
    _match(service, config, "70")
    assert config.read_text(encoding="utf-8") == "threshold = 70\n"


def test_match_family_n_sets_that_family_only(tmp_path: Path) -> None:
    service = _service(tmp_path, score=64)
    prefs = tmp_path / "profile" / "preferences.toml"

    reply = _match(service, tmp_path / "config.local.toml", "IA", "60")

    assert "IA" in reply and "65 → 60" in reply
    assert prefs.read_text(encoding="utf-8") == PREFS.replace(
        '[families.ai]\nlabel = "IA"\n', '[families.ai]\nthreshold = 60\nlabel = "IA"\n'
    )
    assert not (tmp_path / "config.local.toml").exists()
    assert len(_bridge_card(service, "ai")) == 1  # 64 ≥ 60 at once


def test_match_family_replaces_an_existing_value_keeping_its_comment(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    prefs = tmp_path / "profile" / "preferences.toml"
    reply = _match(service, tmp_path / "config.local.toml", "backend", "45")
    assert "50 → 45" in reply
    assert prefs.read_text(encoding="utf-8") == PREFS.replace(
        "threshold = 50  # laxer", "threshold = 45  # laxer"
    )


def test_match_family_without_families_table_keeps_every_builtin(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path, prefs='[location]\ncity = "Barcelona"\n')
    before = [f.id for f in service.preferences.families.families]

    _match(service, tmp_path / "config.local.toml", "backend", "40")

    after = service.preferences.families
    assert [f.id for f in after.families] == before
    assert after.default.id == before[0]
    assert after.resolve("backend").threshold == 40


def test_invalid_input_writes_nothing(tmp_path: Path) -> None:
    config = tmp_path / "config.local.toml"
    config.write_text(LOCAL, encoding="utf-8")
    service = _service(tmp_path)
    prefs = tmp_path / "profile" / "preferences.toml"

    for args in (["101"], ["-1"], ["abc"], ["60.5"], ["ai", "x"], ["1", "2", "3"]):
        reply = _match(service, config, *args)
        assert reply.startswith(("⚠️", "Usage: /match")), args
    unknown = _match(service, config, "frontend", "50")
    assert "frontend" in unknown and "IA" in unknown and "Backend" in unknown

    assert config.read_text(encoding="utf-8") == LOCAL
    assert prefs.read_text(encoding="utf-8") == PREFS
    assert service.threshold == 65
    assert _bridge_card(service) == []  # 64 < 65: still no card


def test_family_gate_needs_a_profile(tmp_path: Path) -> None:
    service = _service(tmp_path, prefs=None, profile=False)
    reply = _match(service, tmp_path / "config.local.toml", "ai", "50")
    assert reply.startswith("⚠️") and "profile" in reply


def test_spanish_reply(tmp_path: Path) -> None:
    service = _service(tmp_path)
    message = FakeMessage()
    context = FakeContext(service, args=["abc"])
    context.bot_data[bot._LANG_KEY] = "es"
    context.bot_data[bot._CONFIG_PATH_KEY] = tmp_path / "config.local.toml"
    asyncio.run(bot.match_command(FakeUpdate(message=message), context))
    assert "entero" in message.replies[0]


def test_threshold_still_read_from_config_toml_without_local_override(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from cva.config import Settings

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CVA_TELEGRAM_TOKEN", "1:x")
    (tmp_path / "config.toml").write_text("threshold = 58\n", encoding="utf-8")
    assert Settings(_env_file=None).threshold == 58
    (tmp_path / "config.local.toml").write_text("threshold = 61\n", encoding="utf-8")
    assert Settings(_env_file=None).threshold == 61


def test_a_file_that_cannot_be_written_changes_nothing(tmp_path: Path) -> None:
    config = tmp_path / "config.local.toml"
    config.mkdir()  # not a file: the write fails
    service = _service(tmp_path)

    reply = _match(service, config, "60")

    assert reply.startswith("⚠️") and "nothing changed" in reply
    assert service.threshold == 65
    assert _bridge_card(service) == []


def test_notify_min_score_blocks_match_changes_and_is_shown(tmp_path: Path) -> None:
    """notify_min_score overrides every family gate, so /match cannot change
    what reaches Telegram: it refuses, writes nothing, and the overview names
    the override as the effective gate."""
    config = tmp_path / "config.local.toml"
    config.write_text(LOCAL, encoding="utf-8")
    service = _service(tmp_path, score=64, notify_min_score=55)
    prefs = tmp_path / "profile" / "preferences.toml"

    for args in (["70"], ["backend", "70"]):
        reply = _match(service, config, *args)
        assert reply.startswith("⚠️") and "notify_min_score" in reply, args
    assert config.read_text(encoding="utf-8") == LOCAL
    assert prefs.read_text(encoding="utf-8") == PREFS
    assert service.threshold == 65

    overview = _match(service, config)
    assert "notify_min_score" in overview and "55" in overview
    assert len(_bridge_card(service, min_score=55)) == 1  # 64 ≥ 55, unchanged


def test_threshold_env_blocks_the_global_value_only(tmp_path: Path) -> None:
    """CVA_THRESHOLD beats config.local.toml after a restart, so a global
    /match would silently revert: it refuses; a family value still works."""
    config = tmp_path / "config.local.toml"
    config.write_text(LOCAL, encoding="utf-8")
    service = _service(tmp_path, threshold_env=True)

    reply = _match(service, config, "70")
    assert reply.startswith("⚠️") and "CVA_THRESHOLD" in reply
    assert config.read_text(encoding="utf-8") == LOCAL
    assert service.threshold == 65
    assert "CVA_THRESHOLD" in _match(service, config)

    assert "50 → 45" in _match(service, config, "backend", "45")


def test_from_settings_detects_the_threshold_env(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from cva.service import threshold_from_env

    env_file = tmp_path / ".env"
    monkeypatch.delenv("CVA_THRESHOLD", raising=False)
    assert threshold_from_env(env_file) is False  # no .env either
    env_file.write_text("# CVA_THRESHOLD=1\nCVA_TELEGRAM_TOKEN=x\n", encoding="utf-8")
    assert threshold_from_env(env_file) is False  # commented out
    env_file.write_text("export CVA_THRESHOLD=60\n", encoding="utf-8")
    assert threshold_from_env(env_file) is True
    env_file.unlink()
    monkeypatch.setenv("cva_threshold", "60")
    assert threshold_from_env(env_file) is True
