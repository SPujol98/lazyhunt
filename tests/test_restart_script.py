"""scripts/restart_bot.ps1: pull, stop the bot task and leftovers, start it again.

Owner, 2026-12-28: "que haga las 3 cosas, git pull, end y run del tiron [...]
que tambien cierre la terminal que se abre al ejecutar RUN". No PowerShell on
the CI runners, so this pins the script's steps and their order.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "restart_bot.ps1"


def _code() -> str:
    lines = SCRIPT.read_text(encoding="ascii").splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#"))


def test_script_is_ascii_for_windows_powershell() -> None:
    SCRIPT.read_bytes().decode("ascii")  # PowerShell 5.1 misreads BOM-less UTF-8


def test_pull_then_end_then_kill_leftovers_then_run() -> None:
    code = _code()
    steps = [
        "git pull --ff-only",
        "schtasks /End /TN $TaskName",
        "taskkill /T /F /PID",
        "schtasks /Run /TN $TaskName",
    ]
    positions = [code.index(step) for step in steps]
    assert positions == sorted(positions)


def test_a_failed_pull_stops_before_touching_the_bot() -> None:
    code = _code()
    pull = code.index("git pull --ff-only")
    guard = code.index("if ($LASTEXITCODE -ne 0)", pull)
    assert code.index("exit 1", guard) < code.index("schtasks /End")


def test_only_this_folders_bot_is_killed() -> None:
    code = _code()
    assert "*bot.py*" in code and "$repo" in code


def test_task_name_is_a_parameter_defaulting_to_the_documented_one() -> None:
    assert '[string]$TaskName = "lazyhunt"' in _code()


def test_running_docs_explain_it() -> None:
    docs = (ROOT / "docs" / "running.md").read_text(encoding="utf-8")
    assert "scripts\\restart_bot.ps1" in docs
