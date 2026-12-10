import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from agents_parser import cli


def test_init_db_creates_database_idempotently_and_prints_path(tmp_path, capsys):
    db_path = tmp_path / "nested" / "t.db"

    assert cli.main(["init-db", "--db-path", str(db_path)]) == 0
    first = capsys.readouterr()
    assert str(db_path) in first.out
    assert first.err == ""
    assert db_path.exists()

    assert cli.main(["init-db", "--db-path", str(db_path)]) == 0
    second = capsys.readouterr()
    assert str(db_path) in second.out

    conn = sqlite3.connect(db_path)
    tables = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    conn.close()
    assert tables == {"sources", "posts", "leads", "lead_hits", "fetch_log", "blocked_hosts"}


@pytest.mark.parametrize("command", ["collect", "parse", "extract", "score", "export"])
def test_unimplemented_commands_are_registered_stderr_and_exit_2(command, tmp_path, capsys):
    code = cli.main([command, "--db-path", str(tmp_path / "t.db")])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert captured.err.strip() == "не реализовано в этой задаче"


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
    assert str(db_path) in completed.stdout
    assert completed.stderr == ""
    assert db_path.exists()




def test_module_help_and_stub_do_not_crash_in_cp1252_windows_console(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    help_run = subprocess.run(
        [sys.executable, "-m", "agents_parser", "init-db", "--help"],
        cwd=project_root,
        capture_output=True,
        check=False,
    )
    assert help_run.returncode == 0
    assert "текущего cwd".encode("utf-8") in help_run.stdout

    stub_run = subprocess.run(
        [sys.executable, "-m", "agents_parser", "collect", "--db-path", str(tmp_path / "t.db")],
        cwd=project_root,
        capture_output=True,
        check=False,
    )
    assert stub_run.returncode == 2
    assert stub_run.stderr.decode("utf-8").strip() == "не реализовано в этой задаче"

def test_default_db_path_is_created_relative_to_current_cwd(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["init-db"]) == 0
    capsys.readouterr()
    assert (tmp_path / "data" / "leads.db").exists()
