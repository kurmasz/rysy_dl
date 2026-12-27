"""
Tests for the build history a circuit database keeps (CircuitDatabase.start_build, finish_build,
build_history), for what generate-circuits, select_circuits, and selected_circuits_db record in it,
and for the db-info command that shows it.
"""

import os
import sqlite3
import sys

import networkx as nx
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from rysy_dl import circuit_database, cli
from rysy_dl.circuit_database import CircuitDatabase


def _and_tree(num_inputs):
    """A circuit with `num_inputs` sources all feeding a single AND gate."""
    graph = nx.DiGraph()
    for source in range(num_inputs):
        graph.add_node(source, gate='src')
    graph.add_node(num_inputs, gate='AND')
    for source in range(num_inputs):
        graph.add_edge(source, num_inputs)
    return graph


def _even_inputs(netlist):
    return sum(1 for _, gate in netlist.nodes(data='gate') if gate == 'src') % 2 == 0


SOURCE_RECIPE = "# AND trees of 2 to 5 inputs.\nnum_inputs: 2-5\n"


def _make_source(path):
    """A database of AND trees with 2, 3, 4, and 5 inputs, with one recorded build."""
    circuit_database.create(path)
    with CircuitDatabase(path) as db:
        build_id = db.start_build('generate-circuits', {'num_inputs': (2, 5)}, recipe=SOURCE_RECIPE)
        for num_inputs in (2, 3, 4, 5):
            db.add(_and_tree(num_inputs))
        db.finish_build(build_id, 4, run_seconds=1.5)
    return path


@pytest.fixture
def source(tmp_path):
    return _make_source(str(tmp_path / "source.sqlite"))


def _history(path):
    with CircuitDatabase(path, read_only=True) as db:
        return db.build_history()


# ── recording and reading builds ──────────────────────────────────────────────────────────────

def test_a_new_database_has_no_build_history(tmp_path):
    path = str(tmp_path / "new.sqlite")
    circuit_database.create(path)

    assert _history(path) == []


def test_a_database_without_the_builds_table_opens_read_only_with_no_history(tmp_path):
    path = str(tmp_path / "older.sqlite")
    circuit_database.create(path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT name FROM sqlite_master WHERE name = 'builds'").fetchone() is None

    assert _history(path) == []


def test_a_finished_build_is_read_back(source):
    [build] = _history(source)

    assert build['tool'] == 'generate-circuits'
    assert build['settings'] == {'num_inputs': [2, 5]}
    assert build['recipe'] == SOURCE_RECIPE
    assert build['circuits_added'] == 4
    assert build['run_seconds'] == 1.5
    assert build['results'] is None
    assert build['rysy_dl_version'] == circuit_database.rysy_dl_version()
    assert build['started'][:4].isdigit() and 'T' in build['started']
    assert build['finished'] >= build['started']


def test_a_build_that_does_not_finish_is_kept_as_unfinished(tmp_path):
    path = str(tmp_path / "partial.sqlite")
    circuit_database.create(path)
    with CircuitDatabase(path) as db:
        db.start_build('generate-circuits', {})
        db.add(_and_tree(2))

    [build] = _history(path)
    assert build['finished'] is None
    assert build['circuits_added'] is None


def test_finish_build_keeps_results(tmp_path):
    path = str(tmp_path / "db.sqlite")
    circuit_database.create(path)
    with CircuitDatabase(path) as db:
        db.finish_build(db.start_build('x', {}), 0, results={'num_matched': 3})

    assert _history(path)[0]['results'] == {'num_matched': 3}


def test_a_read_only_database_cannot_record_a_build(source):
    with CircuitDatabase(source, read_only=True) as db:
        with pytest.raises(sqlite3.OperationalError):
            db.start_build('x', {})


@pytest.mark.parametrize("path, label", [
    (None, f"{circuit_database.DEFAULT_DB_PATH.name} (the default database)"),
    ('@mine.sqlite', '@mine.sqlite'),
    ('/home/someone/dbs/mine.sqlite', 'mine.sqlite'),
    ('mine.sqlite', 'mine.sqlite'),
])
def test_db_label_names_a_database_without_its_folders(path, label):
    assert circuit_database.db_label(path) == label


# ── select_circuits and selected_circuits_db ──────────────────────────────────────────────────

def test_select_circuits_records_the_selection_and_the_source_history(source, tmp_path):
    dest = str(tmp_path / "selected.sqlite")

    circuit_database.select_circuits(source, dest, [_even_inputs], num_inputs=(3, 5))

    [build] = _history(dest)
    assert build['tool'] == 'select_circuits'
    assert build['circuits_added'] == 1
    assert build['results'] == {'num_matched': 3, 'num_examined': 3}
    settings = build['settings']
    assert settings['source'] == 'source.sqlite'
    assert settings['column_filters'] == {'num_inputs': [3, 5]}
    assert settings['netlist_filters'] == ['_even_inputs']
    assert settings['max_circuits'] is None and settings['seed'] is None
    assert settings['source_history'] == _history(source)


def test_select_circuits_records_an_at_name_as_given(tmp_path):
    _make_source('@trees.sqlite')

    circuit_database.select_circuits('@trees.sqlite', str(tmp_path / "d.sqlite"), num_inputs=2)

    assert _history(str(tmp_path / "d.sqlite"))[0]['settings']['source'] == '@trees.sqlite'


def test_select_circuits_from_the_default_database_says_so(tmp_path):
    dest = str(tmp_path / "d.sqlite")

    circuit_database.select_circuits(None, dest, max_circuits=3, seed=1, num_inputs=2, num_gates_core=2)

    settings = _history(dest)[0]['settings']
    assert settings['source'].endswith('(the default database)')
    assert settings['max_circuits'] == 3 and settings['seed'] == 1


def test_selecting_into_an_existing_database_adds_a_second_record(source, tmp_path):
    dest = str(tmp_path / "d.sqlite")
    circuit_database.select_circuits(source, dest, num_inputs=2)
    circuit_database.select_circuits(source, dest, num_inputs=3)

    assert [b['settings']['column_filters'] for b in _history(dest)] == [{'num_inputs': 2}, {'num_inputs': 3}]


def test_selected_circuits_db_records_its_settings(source, tmp_path):
    question = tmp_path / "question"
    question.mkdir()

    with circuit_database.selected_circuits_db(question / "g3.sqlite") as db:
        db.add_selected(source=source, num_circuits=2, num_inputs=(2, 5))

    [build] = _history(str(question / "g3.sqlite"))
    assert build['tool'] == 'selected_circuits_db'
    assert build['circuits_added'] == 2
    settings = build['settings']
    assert settings['name'] == 'g3.sqlite'
    assert (settings['max_circuits'], settings['seed']) == (2, 0)
    assert settings['source_history'][0]['recipe'] == SOURCE_RECIPE


# ── generate-circuits ─────────────────────────────────────────────────────────────────────────

RECIPE = """# Three-input circuits.
num_inputs: 3
num_gates: 2-3
gate_assignment: all
reject_redundant_inputs: true
"""


@pytest.fixture
def recipe(tmp_path):
    path = tmp_path / "recipes" / "three.cfg"
    path.parent.mkdir()
    path.write_text(RECIPE)
    return str(path)


def test_generate_circuits_records_its_settings_and_recipe(recipe, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: 7)
    db_path = str(tmp_path / "out.sqlite")

    cli.main(['generate-circuits', '--config', recipe, '--workers', '0', db_path])

    [build] = _history(db_path)
    assert build['tool'] == 'generate-circuits'
    assert build['circuits_added'] == 7
    assert build['finished'] is not None and build['run_seconds'] is not None
    assert build['recipe'] == RECIPE
    settings = build['settings']
    assert settings['config'] == 'three.cfg'
    assert (settings['num_inputs'], settings['num_gates'], settings['workers']) == ([3, 3], [2, 3], 0)
    assert settings['reject_redundant_inputs'] is True
    assert settings['circuit_filters'][-1] == 'no_redundant_gate_inputs'
    assert 'output_dir' not in settings and 'status_interval' not in settings


def test_generate_circuits_without_a_config_file_records_no_recipe(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: 0)
    db_path = str(tmp_path / "out.sqlite")

    cli.main(['generate-circuits', '--num-inputs', '2', '--gate-assignment', 'and-only', db_path])

    [build] = _history(db_path)
    assert build['recipe'] is None
    assert 'config' not in build['settings']
    assert build['settings']['circuit_filters'] == []


def test_generate_circuits_that_stops_partway_leaves_an_unfinished_record(recipe, tmp_path, monkeypatch):
    def interrupted(**kw):
        kw['db'].add(_and_tree(3))
        raise KeyboardInterrupt
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', interrupted)
    db_path = str(tmp_path / "out.sqlite")

    with pytest.raises(KeyboardInterrupt):
        cli.main(['generate-circuits', '--config', recipe, db_path])

    [build] = _history(db_path)
    assert build['finished'] is None


def test_generate_circuits_insert_adds_a_record_and_overwrite_starts_over(recipe, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: 1)
    db_path = str(tmp_path / "out.sqlite")

    cli.main(['generate-circuits', '--config', recipe, db_path])
    cli.main(['generate-circuits', '--config', recipe, '--if-exists', 'insert', db_path])
    assert len(_history(db_path)) == 2

    cli.main(['generate-circuits', '--config', recipe, '--if-exists', 'overwrite', db_path])
    assert len(_history(db_path)) == 1


# ── db-info ───────────────────────────────────────────────────────────────────────────────────

def test_db_info_shows_counts_and_the_history_of_the_source_too(source, tmp_path, capsys):
    dest = str(tmp_path / "selected.sqlite")
    circuit_database.select_circuits(source, dest, num_inputs=(3, 4))

    cli.main(['db-info', dest])

    out = capsys.readouterr().out
    assert f"{dest} (" in out and "): 2 circuits" in out
    assert "         3      1         1" in out
    assert "How it was built:\n  1. select_circuits, " in out
    assert "added 2 circuits in " in out
    assert "     source: source.sqlite\n" in out
    assert "     column_filters: num_inputs=3-4\n" in out
    assert "     num_matched: 2\n" in out
    assert "     How source.sqlite was built:\n       1. generate-circuits, " in out
    assert "added 4 circuits in 1.5s" in out
    assert "          num_inputs: 2-5\n" in out
    assert "          recipe:\n            | # AND trees of 2 to 5 inputs.\n            | num_inputs: 2-5\n" in out


def test_db_info_names_the_recipe_file(recipe, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: 0)
    db_path = str(tmp_path / "out.sqlite")
    cli.main(['generate-circuits', '--config', recipe, db_path])
    capsys.readouterr()

    cli.main(['db-info', db_path])

    assert "\n     recipe (three.cfg):\n       | # Three-input circuits.\n" in capsys.readouterr().out


def test_db_info_says_when_a_build_did_not_finish(tmp_path, capsys):
    path = str(tmp_path / "partial.sqlite")
    circuit_database.create(path)
    with CircuitDatabase(path) as db:
        db.start_build('generate-circuits', {})

    cli.main(['db-info', path])

    assert ": did not finish\n" in capsys.readouterr().out


def test_db_info_says_when_there_is_no_history(tmp_path, capsys):
    path = str(tmp_path / "plain.sqlite")
    circuit_database.create(path)

    cli.main(['db-info', path])

    out = capsys.readouterr().out
    assert "): 0 circuits\n" in out
    assert "No build history recorded" in out


def test_db_info_defaults_to_the_packaged_database(capsys):
    cli.main(['db-info'])

    assert capsys.readouterr().out.startswith(f"{circuit_database.DEFAULT_DB_PATH} (")


def test_db_info_reports_a_missing_database(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli.main(['db-info', str(tmp_path / "missing.sqlite")])

    assert exc_info.value.code == 1
    assert "not found" in capsys.readouterr().err


@pytest.mark.parametrize("value, text", [
    (None, "none"), (True, "true"), (False, "false"), (13, "13"), ("all", "all"),
    ([2, 4], "2-4"), ([3, 3], "3"), (["a", "b"], "a, b"), ([], "none"),
    ({"num_inputs": [3, 4], "depth": 2}, "num_inputs=3-4, depth=2"), ({}, "none"),
])
def test_format_setting(value, text):
    assert cli._format_setting(value) == text
