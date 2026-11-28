"""``/match`` writers: the notify gate from Telegram (only-matches S6).

The global gate goes to ``threshold`` in ``config.local.toml`` (the
machine-local layer, read after ``config.toml``); a family's gate goes to
``[families.<id>] threshold`` in the profile's ``preferences.toml``. Both
writers change only that one line (every other byte and comment kept), check
the result the way the bot would load it, and replace the file atomically,
its mode kept and a symlinked file written through its link. ``ValueError`` /
``OSError`` leave the file as it was.
"""

import re
import stat
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from cva.config import check_toml_settings
from cva.fsutil import atomic_write
from cva.onboarding.snapshot import write_target
from cva.profile_identity import ProfileError
from cva.profile_prefs import preferences_from_data
from cva.setup.wizard import _trailing_comment, toml_set_key

THRESHOLD_KEY: Final[str] = "threshold"


def _read(path: Path) -> str:
    # Bytes as they are (``read_text`` would turn CRLF into LF).
    return path.read_bytes().decode("utf-8") if path.is_file() else ""


def _replace(path: Path, text: str) -> None:
    mode = stat.S_IMODE(path.stat().st_mode) if path.is_file() else None
    atomic_write(write_target(path), text, mode=mode)


def save_threshold(config_path: Path, value: int) -> None:
    """Set ``threshold = <value>`` in ``config_path`` (``config.local.toml``);
    the result must load with the :class:`~cva.config.Settings` validators,
    merged over the ``config.toml`` next to it."""
    text = toml_set_key(_read(config_path), THRESHOLD_KEY, value)
    shared = config_path.parent / "config.toml"
    documents = [tomllib.loads(shared.read_text("utf-8"))] if shared.is_file() else []
    check_toml_settings(*documents, tomllib.loads(text))
    _replace(config_path, text)


def _header(line: str) -> str | None:
    """The table name of a ``[a.b]`` header line (``None`` for other lines)."""
    match = re.match(r"^\s*\[\s*([^\[\]]+?)\s*\]\s*(#.*)?$", line.rstrip("\r\n"))
    if match is None:
        return None
    return ".".join(part.strip() for part in match.group(1).split("."))


def toml_set_family_key(
    base_text: str,
    family_id: str,
    key: str,
    value: int,
    *,
    declare: Sequence[str] = (),
) -> str:
    """``base_text`` with ``key = <value>`` in the ``[families.<family_id>]``
    table.

    The line that assigns ``key`` in that table is replaced (a comment ending
    it is kept); without one, the line goes right after the table header;
    without the table, the header and the line are appended. ``declare``
    names families to add as empty ``[families.<id>]`` tables first, in
    order, when they have no table yet (a profile without ``[families]`` uses
    the built-in families: declaring them keeps them all). Every other line
    keeps its exact bytes. The result is parsed back (``ValueError`` when it
    is not TOML or does not hold ``value``).
    """
    eol = "\r\n" if "\r\n" in base_text else "\n"
    lines = base_text.splitlines(keepends=True)
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += eol
    headers = {_header(line) for line in lines}
    for fid in (*declare, family_id):
        name = f"families.{fid}"
        if name not in headers:
            if lines and lines[-1].strip():
                lines.append(eol)
            lines.append(f"[{name}]{eol}")
            headers.add(name)
    target = f"families.{family_id}"
    start = next(i for i, line in enumerate(lines) if _header(line) == target)
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")),
        len(lines),
    )
    assign = re.compile(rf"^\s*{re.escape(key)}\s*=")
    found = next((i for i in range(start + 1, end) if assign.match(lines[i])), None)
    if found is None:
        lines.insert(start + 1, f"{key} = {value}{eol}")
    else:
        line = lines[found]
        ending = line[len(line.rstrip("\r\n")) :]
        comment = _trailing_comment(line.split("=", 1)[1])
        lines[found] = f"{key} = {value}{comment}{ending}"
    text = "".join(lines)
    try:
        parsed = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"the result is not valid TOML: {exc}") from exc
    if parsed.get("families", {}).get(family_id, {}).get(key) != value:
        raise ValueError(f"[{target}] {key} could not be set")
    return text


def save_family_threshold(
    preferences_path: Path,
    family_id: str,
    value: int,
    *,
    family_ids: Sequence[str],
) -> None:
    """Set ``[families.<family_id>] threshold = <value>`` in
    ``preferences_path``. ``family_ids`` are the profile's families now, in
    order: the result must load with the strict preferences loader and keep
    exactly those families (and that order), or nothing is written."""
    base = _read(preferences_path)
    has_families = "families" in tomllib.loads(base)
    declare = () if has_families else tuple(family_ids)
    text = toml_set_family_key(base, family_id, THRESHOLD_KEY, value, declare=declare)
    try:
        prefs = preferences_from_data(tomllib.loads(text))
    except ProfileError as exc:
        raise ValueError(str(exc)) from exc
    families = prefs.families
    if [f.id for f in families.families] != list(family_ids):
        raise ValueError("the role families would change")
    if families.resolve(family_id).threshold != value:
        raise ValueError(f"[families.{family_id}] threshold could not be set")
    _replace(preferences_path, text)
