import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from agents_parser import cli


def test_init_db_creates_database_idempotently_and_prints_json_path(tmp_path, capsys):
    db_path = tmp_path / "nested" / "t.db"

    assert cli.main(["init-db", "--db-path", str(db_path)]) == 0
    first = capsys.readouterr()
    first_payload = json.loads(first.out)
    assert Path(first_payload["db_path"]) == db_path.resolve()
    assert first_payload["initialized"] is True
    assert first.err == ""
    assert db_path.exists()

    assert cli.main(["init-db", "--db-path", str(db_path)]) == 0
    second = capsys.readouterr()
    second_payload = json.loads(second.out)
    assert Path(second_payload["db_path"]) == db_path.resolve()
    assert second_payload["initialized"] is True
    assert second.err == ""

    conn = sqlite3.connect(db_path)
    tables = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    conn.close()
    assert tables == {"sources", "posts", "leads", "lead_hits", "fetch_log", "blocked_hosts"}


def test_register_composition_wires_every_command_to_its_module():
    parser = cli.build_parser()
    expected = {
        "init-db": "agents_parser.cli",
        "collect": "agents_parser.collect",
        "parse": "agents_parser.channel",
        "extract": "agents_parser.extract",
        "score": "agents_parser.score",
        "export": "agents_parser.export",
    }
    for command, module_name in expected.items():
        args = parser.parse_args([command])
        assert args.handler.__module__ == module_name


@pytest.mark.parametrize(
    ("command", "expected_code"),
    [
        ("collect", 2),
        ("parse", 2),
        ("extract", 2),
        ("score", 2),
        ("export", 3),
    ],
)
def test_missing_database_is_clear_error_not_traceback(command, expected_code, tmp_path, capsys):
    db_path = tmp_path / "missing.db"

    code = cli.main([command, "--db-path", str(db_path)])
    captured = capsys.readouterr()

    assert code == expected_code
    assert captured.out == ""
    assert str(db_path) in captured.err
    assert "БД" in captured.err
    assert "Traceback" not in captured.err
    assert not db_path.exists()


@pytest.mark.parametrize(
    ("command", "expected_code"),
    [
        ("collect", 2),
        ("parse", 2),
        ("extract", 2),
        ("score", 2),
        ("export", 3),
    ],
)
def test_non_sqlite_database_is_clear_error_not_traceback(command, expected_code, tmp_path, capsys):
    db_path = tmp_path / "broken.db"
    db_path.write_bytes(b"this is not a sqlite database")

    code = cli.main([command, "--db-path", str(db_path)])
    captured = capsys.readouterr()

    assert code == expected_code
    assert captured.out == ""
    assert str(db_path) in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.parametrize(
    ("command", "expected_code"),
    [
        ("collect", 2),
        ("parse", 2),
        ("extract", 2),
        ("score", 2),
        ("export", 3),
    ],
)
def test_sqlite_file_without_project_schema_is_rejected(command, expected_code, tmp_path, capsys):
    db_path = tmp_path / "empty.db"
    conn = sqlite3.connect(db_path)
    conn.close()

    code = cli.main([command, "--db-path", str(db_path)])
    captured = capsys.readouterr()

    assert code == expected_code
    assert captured.out == ""
    assert str(db_path) in captured.err
    assert "схем" in captured.err.lower()
    assert "Traceback" not in captured.err


def test_collect_missing_seed_file_is_clear_error_not_traceback(tmp_path, capsys):
    db_path = tmp_path / "leads.db"
    assert cli.main(["init-db", "--db-path", str(db_path)]) == 0
    capsys.readouterr()
    missing_seed = tmp_path / "missing-seeds.txt"

    code = cli.main([
        "collect",
        "--db-path",
        str(db_path),
        "--seed-file",
        str(missing_seed),
    ])
    captured = capsys.readouterr()

    assert code == 2
    assert captured.out == ""
    assert str(missing_seed) in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.parametrize(
    ("command", "expected_code"),
    [
        ("collect", 2),
        ("parse", 2),
        ("extract", 2),
        ("score", 2),
        ("export", 3),
    ],
)
def test_database_path_that_is_directory_is_clear_error(command, expected_code, tmp_path, capsys):
    db_path = tmp_path / "database-directory"
    db_path.mkdir()

    code = cli.main([command, "--db-path", str(db_path)])
    captured = capsys.readouterr()

    assert code == expected_code
    assert captured.out == ""
    assert str(db_path) in captured.err
    assert "не является файлом" in captured.err
    assert "Traceback" not in captured.err


def test_init_db_path_inside_regular_file_is_clear_error(tmp_path, capsys):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("file", encoding="utf-8")
    db_path = blocker / "leads.db"

    code = cli.main(["init-db", "--db-path", str(db_path)])
    captured = capsys.readouterr()

    assert code == 2
    assert captured.out == ""
    assert str(db_path.parent) in captured.err or str(db_path) in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.parametrize(("command", "flag"), [("collect", "--limit"), ("parse", "--limit"), ("parse", "--max-pages")])
@pytest.mark.parametrize("bad_value", ["0", "-2", "not-an-int"])
def test_limit_and_max_pages_require_positive_integers(command, flag, bad_value, capsys):
    with pytest.raises(SystemExit) as excinfo:
        cli.main([command, flag, bad_value])
    captured = capsys.readouterr()

    assert excinfo.value.code == 2
    assert captured.out == ""
    assert captured.err != ""


@pytest.mark.parametrize("command", ["init-db", "collect", "parse", "extract", "score", "export"])
def test_every_command_help_documents_db_path_relative_to_current_cwd(command, capsys):
    with pytest.raises(SystemExit) as excinfo:
        cli.main([command, "--help"])
    captured = capsys.readouterr()
    assert excinfo.value.code == 0
    assert "--db-path" in captured.out
    assert "data/leads.db" in captured.out
    assert "текущего cwd" in captured.out


def test_python_module_entrypoint_runs_init_db(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    db_path = tmp_path / "module.db"
    completed = subprocess.run(
        [sys.executable, "-m", "agents_parser", "init-db", "--db-path", str(db_path)],
        cwd=project_root,
        text=True,
        capture_output=True,
        check=False,
    )
    assert completed.returncode == 0
    payload = json.loads(completed.stdout)
    assert Path(payload["db_path"]) == db_path.resolve()
    assert payload["initialized"] is True
    assert completed.stderr == ""
    assert db_path.exists()


def test_module_help_and_database_error_do_not_crash_in_cp1252_windows_console(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    help_run = subprocess.run(
        [sys.executable, "-m", "agents_parser", "init-db", "--help"],
        cwd=project_root,
        capture_output=True,
        check=False,
    )
    assert help_run.returncode == 0
    assert "текущего cwd".encode("utf-8") in help_run.stdout

    db_path = tmp_path / "missing.db"
    error_run = subprocess.run(
        [sys.executable, "-m", "agents_parser", "collect", "--db-path", str(db_path)],
        cwd=project_root,
        capture_output=True,
        check=False,
    )
    stderr = error_run.stderr.decode("utf-8")
    assert error_run.returncode == 2
    assert error_run.stdout == b""
    assert str(db_path) in stderr
    assert "Traceback" not in stderr


def test_default_db_path_is_created_relative_to_current_cwd(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["init-db"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert Path(payload["db_path"]) == (tmp_path / "data" / "leads.db").resolve()
    assert (tmp_path / "data" / "leads.db").exists()
