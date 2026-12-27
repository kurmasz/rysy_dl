"""Where '@name' database names point: rysy_dl's own folder, then RYSY_DL_DB_DIR or ~/.rysy_dl/db."""

import os
import re
import sqlite3
from pathlib import Path

import pytest

import rysy_dl
from rysy_dl import circuit_database, cli
from rysy_dl import db as db_names
from rysy_dl.circuit_database import CircuitDatabase
from rysy_dl.db import DB_DIR, DEFAULT_DB_PATH, builtin_names, db_not_found_message, resolve_db_path, user_db_dir

PACKAGED_NAME = DEFAULT_DB_PATH.name


@pytest.fixture
def user_dir(tmp_path):
    """The user database folder the autouse fixture in conftest.py points RYSY_DL_DB_DIR at."""
    return tmp_path / 'user_dbs'


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Unset RYSY_DL_DB_DIR and make a temporary folder the home directory; returns it."""
    home = tmp_path / 'home'
    monkeypatch.delenv('RYSY_DL_DB_DIR')
    monkeypatch.setattr(Path, 'home', lambda: home)
    return home


def _make_db(path):
    """Create a database at `path` holding one 2-input AND circuit."""
    import networkx as nx
    circuit_database.create(str(path))
    graph = nx.DiGraph()
    graph.add_nodes_from((0, 1), gate='src')
    graph.add_node(2, gate='AND')
    graph.add_edges_from([(0, 2), (1, 2)])
    with CircuitDatabase(str(path)) as db:
        db.add(graph)


# ── user_db_dir ───────────────────────────────────────────────────────────────────────────────

def test_user_db_dir_comes_from_the_environment_variable(user_dir):
    assert user_db_dir() == user_dir


def test_user_db_dir_expands_tilde(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('USERPROFILE', str(tmp_path))
    monkeypatch.setenv('RYSY_DL_DB_DIR', '~/circuits')

    assert user_db_dir() == tmp_path / 'circuits'


def test_user_db_dir_defaults_to_a_folder_in_home(home):
    assert user_db_dir() == home / '.rysy_dl' / 'db'


def test_empty_environment_variable_means_the_default(home, monkeypatch):
    monkeypatch.setenv('RYSY_DL_DB_DIR', '')

    assert user_db_dir() == home / '.rysy_dl' / 'db'


# ── resolve_db_path ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('db_path', [None, 'local.sqlite', 'dir/at@sign.sqlite', Path('@not_a_name.sqlite')])
def test_paths_that_are_not_at_names_are_unchanged(db_path):
    assert resolve_db_path(db_path) is db_path


def test_at_name_finds_a_packaged_database():
    assert resolve_db_path('@' + PACKAGED_NAME) == DB_DIR / PACKAGED_NAME


def test_at_name_not_in_the_package_points_into_the_user_folder(user_dir):
    assert resolve_db_path('@mine.sqlite') == user_dir / 'mine.sqlite'


def test_packaged_database_wins_over_a_user_database_of_the_same_name(user_dir):
    user_dir.mkdir()
    _make_db(user_dir / PACKAGED_NAME)

    assert resolve_db_path('@' + PACKAGED_NAME) == DB_DIR / PACKAGED_NAME


def test_at_name_uses_the_home_default_when_the_variable_is_unset(home):
    assert resolve_db_path('@mine.sqlite') == home / '.rysy_dl' / 'db' / 'mine.sqlite'


# ── creating and opening '@' databases ────────────────────────────────────────────────────────

def test_create_puts_a_new_at_database_in_the_user_folder_creating_it(user_dir):
    assert not user_dir.exists()

    circuit_database.create('@mine.sqlite')

    assert (user_dir / 'mine.sqlite').exists()
    assert not (DB_DIR / 'mine.sqlite').exists()


def test_create_does_not_create_folders_for_plain_paths(tmp_path):
    with pytest.raises(Exception):
        circuit_database.create(str(tmp_path / 'no_such_folder' / 'x.sqlite'))

    assert not (tmp_path / 'no_such_folder').exists()


def test_database_in_the_user_folder_opens_by_at_name(user_dir):
    user_dir.mkdir()
    _make_db(user_dir / 'mine.sqlite')

    with CircuitDatabase('@mine.sqlite', read_only=True) as db:
        assert [entry['num_inputs'] for entry in db.iterate()] == [2]


def test_shared_build_script_finds_its_source_in_the_user_folder(user_dir, tmp_path):
    user_dir.mkdir()
    _make_db(user_dir / 'big.sqlite')
    question = tmp_path / 'question'
    question.mkdir()

    with circuit_database.selected_circuits_db(question / 'q.sqlite') as db:
        counts = db.add_selected(source='@big.sqlite')

    assert counts.num_selected == 1
    assert (question / 'q.sqlite').exists()


def test_selected_circuits_db_builds_an_at_database_in_the_user_folder(user_dir):
    with circuit_database.selected_circuits_db('@mine.sqlite') as db:
        db.add_selected(num_inputs=2, num_gates_core=2)

    assert os.listdir(user_dir) == ['mine.sqlite']


def test_selected_circuits_db_refuses_a_builtin_name():
    with pytest.raises(ValueError, match='reserved'):
        with circuit_database.selected_circuits_db('@builtin_mine.sqlite'):
            pass


# ── here ──────────────────────────────────────────────────────────────────────────────────────

def test_here_is_the_folder_of_the_calling_file_not_the_current_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    assert rysy_dl.here('q.sqlite') == str(Path(__file__).resolve().parent / 'q.sqlite')


def test_here_in_an_imported_module_is_that_modules_folder(tmp_path):
    path = tmp_path / 'helper.py'
    namespace = {'__file__': str(path)}
    exec("from rysy_dl import here\nresult = here('q.sqlite')", namespace)

    assert namespace['result'] == str(tmp_path / 'q.sqlite')


def test_here_without_a_file_says_to_give_a_path():
    with pytest.raises(RuntimeError, match='give the path instead'):
        exec("from rysy_dl import here\nhere('q.sqlite')", {})


# ── missing '@' databases ─────────────────────────────────────────────────────────────────────

def test_missing_at_database_message_says_where_it_looked(user_dir):
    with pytest.raises(FileNotFoundError) as error:
        CircuitDatabase('@missing.sqlite')

    message = str(error.value)
    assert '@missing.sqlite' in message
    assert str(DB_DIR) in message
    assert f"{user_dir} (from RYSY_DL_DB_DIR)" in message
    assert 'change RYSY_DL_DB_DIR' in message


def test_missing_at_database_message_without_the_variable_suggests_setting_it(home):
    message = db_not_found_message('@missing.sqlite')

    assert str(home / '.rysy_dl' / 'db') in message
    assert 'set RYSY_DL_DB_DIR' in message


def test_missing_plain_path_message_is_unchanged(tmp_path):
    path = tmp_path / 'missing.sqlite'
    with pytest.raises(FileNotFoundError, match=r"^Circuit database not found: .*missing\.sqlite$"):
        CircuitDatabase(str(path))


@pytest.mark.parametrize('call', [
    lambda dest: circuit_database.select_circuits('@missing.sqlite', str(dest)),
    lambda dest: circuit_database.upgrade('@missing.sqlite'),
])
def test_other_functions_explain_a_missing_at_database(call, tmp_path):
    with pytest.raises(FileNotFoundError, match='looked in'):
        call(tmp_path / 'out.sqlite')


# ── the command line ──────────────────────────────────────────────────────────────────────────

def _select_args(db_name, source):
    import argparse
    return argparse.Namespace(db_name=db_name, source=source, netlist_filter=None, if_exists='overwrite',
                              max_circuits=None, seed=None, **{name: None for name in cli.VIEW_CIRCUITS_FILTERS})


def test_cli_missing_at_source_explains_where_it_looked(tmp_path, capsys):
    with pytest.raises(SystemExit):
        cli.cmd_select_circuits(_select_args(str(tmp_path / 'out.sqlite'), '@missing.sqlite'))

    assert 'looked in' in capsys.readouterr().err
    assert not (tmp_path / 'out.sqlite').exists()


def test_cli_writes_an_at_database_into_the_user_folder_and_overwrites_it(user_dir, tmp_path):
    source = tmp_path / 'source.sqlite'
    _make_db(source)

    cli.cmd_select_circuits(_select_args('@out.sqlite', str(source)))
    cli.cmd_select_circuits(_select_args('@out.sqlite', str(source)))   # 'overwrite', not added to

    with CircuitDatabase(str(user_dir / 'out.sqlite'), read_only=True) as db:
        assert len(list(db.iterate())) == 1
    assert not os.path.exists('@out.sqlite')


# ── the reserved builtin_ prefix ──────────────────────────────────────────────────────────────

def test_every_shipped_database_has_the_builtin_prefix():
    import tomllib
    from rysy_dl.db import BUILTIN_PREFIX, builtin_names
    with open(Path(__file__).parent.parent / 'pyproject.toml', 'rb') as f:
        package_data = tomllib.load(f)['tool']['setuptools']['package-data']['rysy_dl.db']
    shipped = [name for name in package_data if name.endswith('.sqlite')]

    assert shipped and all(name.startswith(BUILTIN_PREFIX) for name in shipped)
    assert all((DB_DIR / name).exists() for name in shipped)
    assert DEFAULT_DB_PATH.name in shipped
    assert builtin_names() == sorted('@' + name for name in shipped)


def test_builtin_name_never_points_into_the_user_folder(user_dir):
    user_dir.mkdir()
    _make_db(user_dir / 'builtin_mine.sqlite')

    assert resolve_db_path('@builtin_mine.sqlite') == DB_DIR / 'builtin_mine.sqlite'
    with pytest.raises(FileNotFoundError) as error:
        CircuitDatabase('@builtin_mine.sqlite')
    assert f'@{DEFAULT_DB_PATH.name}' in str(error.value)   # lists what does ship


@pytest.mark.parametrize('name', ['@builtin_new.sqlite', '@' + PACKAGED_NAME])
def test_create_refuses_builtin_names(name, user_dir):
    with pytest.raises(ValueError, match='reserved'):
        circuit_database.create(name)

    assert not user_dir.exists()
    assert not (DB_DIR / 'builtin_new.sqlite').exists()


def test_create_allows_builtin_elsewhere_in_a_name(user_dir):
    circuit_database.create('@my_builtin_circuits.sqlite')

    assert (user_dir / 'my_builtin_circuits.sqlite').exists()


def test_select_circuits_refuses_a_builtin_dest(tmp_path, user_dir):
    source = tmp_path / 'source.sqlite'
    _make_db(source)

    with pytest.raises(ValueError, match='reserved'):
        circuit_database.select_circuits(str(source), '@builtin_out.sqlite')

    assert not user_dir.exists()
    assert not (DB_DIR / 'builtin_out.sqlite').exists()


def test_cli_refuses_a_builtin_output_name(tmp_path, capsys):
    source = tmp_path / 'source.sqlite'
    _make_db(source)

    with pytest.raises(SystemExit):
        cli.cmd_select_circuits(_select_args('@builtin_out.sqlite', str(source)))

    assert 'reserved' in capsys.readouterr().err
    assert not (DB_DIR / 'builtin_out.sqlite').exists()


def test_builtin_database_opens_read_only_by_default():
    with CircuitDatabase('@' + PACKAGED_NAME) as db:
        assert db.get_random_entry(num_inputs=None) is not None
        with pytest.raises(sqlite3.OperationalError, match='readonly'):
            db.add(next(db.iterate())['netlist'])


@pytest.mark.parametrize('old_name, new_name', [
    ('@concrete_circuits_n4-8.sqlite', 'builtin_gv1_g2-4.sqlite'),
    ('@builtin_concrete_circuits_n4-8.sqlite', 'builtin_gv1_g2-4.sqlite'),
    ('@builtin_gv1.sqlite', 'builtin_gv1_g2-4.sqlite'),
    ('@circuit_templates_n3-8.sqlite', 'builtin_circuit_templates_n3-8.sqlite'),
])
def test_old_name_of_a_shipped_database_suggests_the_new_one(old_name, new_name):
    with pytest.raises(FileNotFoundError, match=rf'Did you mean @{re.escape(new_name)}\?'):
        CircuitDatabase(old_name)


def test_every_former_name_points_at_a_database_that_ships():
    shipped = {name[1:] for name in builtin_names()}
    assert set(db_names.FORMER_NAMES.values()) <= shipped
