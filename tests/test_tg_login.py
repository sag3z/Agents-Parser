import ast
import importlib.util
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "tg_login.py"
spec = importlib.util.spec_from_file_location("tg_login", SCRIPT)
tg_login = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tg_login)


def test_session_file_appends_extension_outside_checkout(tmp_path):
    checkout = tmp_path / "repo"
    target = tmp_path / "sessions" / "parser"
    assert tg_login.session_file(str(target), checkout) == target.with_name("parser.session")


def test_session_file_keeps_exact_session_suffix(tmp_path):
    checkout = tmp_path / "repo"
    target = tmp_path / "sessions" / "parser.session"
    assert tg_login.session_file(str(target), checkout) == target


def test_session_file_rejects_relative_path(tmp_path):
    with pytest.raises(ValueError, match="абсолютный путь"):
        tg_login.session_file("parser.session", tmp_path / "repo")


def test_session_file_rejects_checkout_even_for_nested_paths(tmp_path):
    checkout = tmp_path / "repo"
    with pytest.raises(ValueError, match="вне checkout"):
        tg_login.session_file(str(checkout / "data" / "parser"), checkout)


def test_checked_api_hash_accepts_32_lowercase_hex():
    value = "0123456789abcdef0123456789abcdef"
    assert tg_login.checked_api_hash(f" {value}\n") == value


def test_checked_api_hash_rejects_masked_short_and_nonhex_values():
    for value in ("•" * 32, "0" * 31, "g" * 32, "0" * 33, "A" * 32):
        with pytest.raises(ValueError, match="32"):
            tg_login.checked_api_hash(value)


def test_login_client_allows_one_dc_migration_and_surfaces_cause():
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "TelegramClient":
            options = {kw.arg: ast.literal_eval(kw.value) for kw in node.keywords if isinstance(kw.value, ast.Constant)}
            assert options["request_retries"] == 1
            assert options["connection_retries"] == 0
            assert options["flood_sleep_threshold"] == 0
            assert options["raise_last_call_error"] is True
            break
    else:
        raise AssertionError("TelegramClient не найден")


def test_login_script_never_prints_entered_secrets():
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    forbidden = ("api_hash", "code", "password", "phone")
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "print":
            printed = ast.unparse(node)
            assert not any(word in printed for word in forbidden)
