from __future__ import annotations

import ast
from pathlib import Path

import pytest

from bot.db.schema import open_db
from bot.engine.economy import ensure_player, player_exists


@pytest.mark.asyncio
async def test_player_exists_is_strictly_read_only(tmp_path: Path) -> None:
    db = await open_db(tmp_path / "no_autocreate.db")
    try:
        assert await player_exists(db, 915223369987788832) is False
        cur = await db.execute("SELECT COUNT(*) FROM players")
        assert int((await cur.fetchone())[0]) == 0

        await ensure_player(db, 1001, "RealPlayer")
        assert await player_exists(db, 1001) is True
        assert await player_exists(db, 915223369987788832) is False
    finally:
        await db.close()


def test_no_cog_or_view_calls_ensure_player_on_target_user() -> None:
    """Prevent regressions where tagging another Discord user in /dau, /thachdau, /tui, /trom, /banghoi auto-creates a player."""
    repo_root = Path(__file__).resolve().parents[1]
    forbidden_targets = {"doi_thu", "muc_tieu", "target", "them_vao_bang", "nguoi_choi"}
    offenders: list[str] = []

    for sub in ("bot/cogs", "bot/views"):
        for py_file in (repo_root / sub).rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    fn = node.func
                    fn_name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                    if fn_name != "ensure_player":
                        continue
                    if len(node.args) >= 2:
                        arg_src = ast.unparse(node.args[1])
                        if any(tok in arg_src for tok in forbidden_targets):
                            offenders.append(f"{py_file.relative_to(repo_root)}:{node.lineno} -> ensure_player(..., {arg_src})")
    assert not offenders, f"Found ensure_player on non-self target user(s): {offenders}"
