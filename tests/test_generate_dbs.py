"""The generate-dbs command and the recipes it builds databases from."""

from pathlib import Path

import pytest

from rysy_dl import cli
from rysy_dl import db as db_names
from rysy_dl.circuit_database import CircuitDatabase

STANDARD = sorted(db_names.standard_recipes())
NOT_SHIPPED = [name for name in STANDARD if not name.startswith(db_names.BUILTIN_PREFIX)]


@pytest.fixture
def user_dir(tmp_path):
    """The user database folder conftest.py points RYSY_DL_DB_DIR at, created."""
    path = tmp_path / 'user_dbs'
    path.mkdir()
    return path


@pytest.fixture
def no_package_dbs(tmp_path, monkeypatch):
    """Make rysy_dl's own db folder look empty, so '@' names resolve to the user folder even in a
    source checkout that holds generated databases (which a test must never write to)."""
    empty = tmp_path / 'package_db'
    empty.mkdir()
    monkeypatch.setattr(db_names, 'DB_DIR', empty)


@pytest.fixture
def runs(monkeypatch):
    """Record each generation generate-circuits would run, instead of running it (no nauty needed)."""
    calls = []
    monkeypatch.setattr(cli, '_run_generate', lambda **options: calls.append(options))
    return calls


def _write_recipe(folder, name, text="# A small test database.\nnum_inputs: 2\nnum_gates: 1-2\n"
                                     "gate_assignment: and-only\n"):
    path = folder / f"{name}.cfg"
    path.write_text(text)
    return path


# ── the recipes themselves ────────────────────────────────────────────────────────────────────

def test_recipes_ship_for_the_builtin_and_standard_databases():
    assert 'builtin_gv1_g2-4' in STANDARD
    assert 'builtin_circuit_templates_n3-8' in STANDARD
    assert NOT_SHIPPED


def test_recipes_are_package_data():
    import tomllib
    with open(Path(__file__).parent.parent / 'pyproject.toml', 'rb') as f:
        package_data = tomllib.load(f)['tool']['setuptools']['package-data']['rysy_dl.db']

    assert 'recipes/*.cfg' in package_data


@pytest.mark.parametrize('name', STANDARD)
def test_every_standard_recipe_is_a_valid_generate_circuits_config(name, tmp_path, runs, capsys):
    recipe = db_names.standard_recipes()[name]

    cli.main(['generate-circuits', '--config', str(recipe), str(tmp_path / 'out.sqlite')])

    assert len(runs) == 1
    assert 'unrecognized' not in capsys.readouterr().err
    assert recipe.read_text().startswith('# ')        # its first line describes it, for --list


def test_default_database_recipe_matches_how_it_was_built(tmp_path, runs):
    recipe = db_names.standard_recipes()['builtin_gv1_g2-4']

    cli.main(['generate-circuits', '--config', str(recipe), str(tmp_path / 'out.sqlite')])

    options = runs[0]
    assert (options['num_sources'], options['num_gates']) == ((2, 4), (2, 4))   # so at most 8 nodes
    assert (options['gate_assignment'], options['not_gates'], options['output_connections']) == ('all', 'all', 'any')
    assert options['max_extra_edges'] == 7
    assert options['circuit_filters'] is not None          # reject_redundant_inputs


# ── building ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('spelling', ['{}', '@{}.sqlite', '{}.sqlite'])
def test_builds_a_standard_database_into_the_user_folder(spelling, user_dir, no_package_dbs, runs):
    name = 'circuit_templates_n3-9'

    cli.main(['generate-dbs', spelling.format(name)])

    assert len(runs) == 1
    assert Path(runs[0]['db'].db_path) == user_dir / f'{name}.sqlite'
    assert (runs[0]['num_sources'], runs[0]['num_gates'], runs[0]['max_nodes']) == ((2, 7), (1, 7), 9)
    assert runs[0]['workers'] == 0


def test_builds_several_databases_in_order(user_dir, no_package_dbs, runs):
    cli.main(['generate-dbs'] + NOT_SHIPPED)

    assert [Path(run['db'].db_path).name for run in runs] == [f'{name}.sqlite' for name in NOT_SHIPPED]


def test_all_builds_every_standard_database_but_not_shipped_or_user_ones(user_dir, no_package_dbs, runs):
    _write_recipe(user_dir, 'mine')

    cli.main(['generate-dbs', '--all'])

    assert [Path(run['db'].db_path).name for run in runs] == [f'{name}.sqlite' for name in NOT_SHIPPED]
    assert all(Path(run['db'].db_path).parent == user_dir for run in runs)


def test_all_with_names_is_an_error(runs, capsys):
    with pytest.raises(SystemExit):
        cli.main(['generate-dbs', '--all', 'circuit_templates_n3-9'])

    assert runs == []
    assert 'not both' in capsys.readouterr().err


def test_passes_workers_and_if_exists_on(user_dir, runs):
    _write_recipe(user_dir, 'mine')
    cli.main(['generate-dbs', 'mine'])
    with CircuitDatabase(str(user_dir / 'mine.sqlite')) as db:   # something for overwrite to remove
        db.add(_and_gate())

    cli.main(['generate-dbs', 'mine', '--workers', '3', '--if-exists', 'overwrite'])

    assert runs[-1]['workers'] == 3
    with CircuitDatabase(str(user_dir / 'mine.sqlite'), read_only=True) as db:
        assert list(db.iterate()) == []


def _and_gate():
    import networkx as nx
    graph = nx.DiGraph()
    graph.add_nodes_from((0, 1), gate='src')
    graph.add_node(2, gate='AND')
    graph.add_edges_from([(0, 2), (1, 2)])
    return graph


def test_builds_the_users_own_recipe(user_dir, runs):
    _write_recipe(user_dir, 'mine')

    cli.main(['generate-dbs', 'mine'])

    assert Path(runs[0]['db'].db_path) == user_dir / 'mine.sqlite'
    assert runs[0]['num_sources'] == (2, 2)


def test_unknown_name_stops_before_building_anything(user_dir, runs, capsys):
    _write_recipe(user_dir, 'mine')

    with pytest.raises(SystemExit):
        cli.main(['generate-dbs', 'mine', 'no_such_db'])

    assert runs == []
    assert not (user_dir / 'mine.sqlite').exists()
    err = capsys.readouterr().err
    assert "no recipe named 'no_such_db'" in err
    assert 'circuit_templates_n3-9' in err and 'mine' in err          # lists what does exist


def test_refuses_to_build_a_database_that_ships(runs, capsys):
    with pytest.raises(SystemExit):
        cli.main(['generate-dbs', 'builtin_gv1_g2-4'])

    assert runs == []
    assert 'generate_builtin_dbs.sh' in capsys.readouterr().err


def test_users_recipe_may_not_reuse_a_standard_name(user_dir, runs, capsys):
    _write_recipe(user_dir, 'circuit_templates_n3-9')

    with pytest.raises(SystemExit):
        cli.main(['generate-dbs', 'circuit_templates_n3-9'])

    assert runs == []
    assert 'same name' in capsys.readouterr().err


def test_users_recipe_may_not_use_the_builtin_prefix(user_dir, runs, capsys):
    _write_recipe(user_dir, 'builtin_mine')

    with pytest.raises(SystemExit):
        cli.main(['generate-dbs', 'builtin_mine'])

    assert runs == []
    assert 'reserved' in capsys.readouterr().err


def test_no_names_is_an_error(capsys):
    with pytest.raises(SystemExit):
        cli.main(['generate-dbs'])

    assert '--list' in capsys.readouterr().err


# ── --list and --show ─────────────────────────────────────────────────────────────────────────

def test_list_shows_every_kind_of_recipe(user_dir, no_package_dbs, capsys):
    _write_recipe(user_dir, 'mine')
    _write_recipe(user_dir, 'circuit_templates_n3-9')       # clashes with a standard recipe
    (user_dir / 'mine.sqlite').write_bytes(b'')

    cli.main(['generate-dbs', '--list'])

    out = capsys.readouterr().out
    standard, rest = out.split('Your databases', 1)
    yours, shipped = rest.split('Databases that ship with rysy_dl', 1)
    assert all(name in standard for name in NOT_SHIPPED)
    assert 'not built yet' in standard
    assert '    mine\n        A small test database.\n' in yours
    assert f"built: {user_dir / 'mine.sqlite'}" in yours
    assert "can't be used" in yours
    assert 'builtin_gv1_g2-4' in shipped


def test_list_with_no_user_recipes(capsys):
    cli.main(['generate-dbs', '--list'])

    assert '(none)' in capsys.readouterr().out


@pytest.mark.parametrize('name', ['builtin_gv1_g2-4', 'circuit_templates_n3-9'])
def test_show_prints_a_recipe(name, capsys):
    cli.main(['generate-dbs', '--show', name])

    assert capsys.readouterr().out == db_names.standard_recipes()[name].read_text()


def test_show_unknown_recipe_is_an_error(capsys):
    with pytest.raises(SystemExit):
        cli.main(['generate-dbs', '--show', 'no_such_db'])

    assert 'no recipe named' in capsys.readouterr().err


# ── missing databases point at their recipe ───────────────────────────────────────────────────

def test_missing_database_with_a_recipe_says_how_to_build_it(user_dir):
    _write_recipe(user_dir, 'mine')

    with pytest.raises(FileNotFoundError, match='To build it, run: rysy_dl generate-dbs mine'):
        CircuitDatabase('@mine.sqlite')


def test_missing_database_without_a_recipe_has_no_build_hint():
    with pytest.raises(FileNotFoundError) as error:
        CircuitDatabase('@no_such_db.sqlite')

    assert 'generate-dbs' not in str(error.value)
