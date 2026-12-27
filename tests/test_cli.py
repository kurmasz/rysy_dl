"""
Unit tests for cli.py.

Covers the config-file merging logic (parse_config_file, _coerce,
apply_config_file) and the generate-circuits / layout subcommands.
Heavy third-party dependencies (schemdraw, matplotlib, ...) are mocked out
before import, same as test_circuit_generator.py, since cli.py imports
modules that depend on them. networkx is deliberately NOT mocked here (see
test_circuit_generator.py's note on this) -- mocking it into sys.modules
would leak into any other test file that needs a real nx.DiGraph, since
sys.modules is shared process-wide for the whole test session.
"""

import argparse
import os
import sys
from unittest.mock import MagicMock

import pytest

# ── mock heavy dependencies before importing the module ──────────────────────
for _mod in ['cairosvg', 'graph_image_gen', 'schemdraw',
             'schemdraw.elements', 'schemdraw.logic', 'schemdraw.elements.elements', 'schemdraw.segments',
             'matplotlib', 'matplotlib.pyplot', 'matplotlib.widgets', 'matplotlib.image']:
    if _mod not in sys.modules:
        _mock = MagicMock()
        _mock.__all__ = []
        sys.modules[_mod] = _mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
from rysy_dl import cli  # noqa: E402


# ── helpers ──────────────────────────────────────────────────────────────────

class FakeDB:
    """Stand-in for circuit_database.CircuitDatabase, used as a context manager."""
    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def start_build(self, tool, settings, recipe=None):
        return 1

    def finish_build(self, build_id, circuits_added, **details):
        pass


def make_args(**overrides):
    """Build a Namespace with every generate-circuits attribute defaulted to
    None (as argparse produces when nothing is given on the command line),
    then apply `overrides`."""
    defaults = {name: None for name in cli.GENERATE_CIRCUITS_DEFAULTS}
    defaults['db_name'] = None
    defaults['config'] = None
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


# ── parse_config_file ─────────────────────────────────────────────────────────

def test_parse_config_file_colon_and_equals(tmp_path):
    cfg = tmp_path / "params.cfg"
    cfg.write_text("dag_size: 9\nmin_fan_in = 3\n")
    assert cli.parse_config_file(str(cfg)) == {'dag_size': '9', 'min_fan_in': '3'}


def test_parse_config_file_ignores_comments_and_blank_lines(tmp_path):
    cfg = tmp_path / "params.cfg"
    cfg.write_text("# a comment\n\ndag_size: 9\n   \n# another\n")
    assert cli.parse_config_file(str(cfg)) == {'dag_size': '9'}


def test_parse_config_file_normalizes_dashes_to_underscores(tmp_path):
    cfg = tmp_path / "params.cfg"
    cfg.write_text("min-fan-in: 3\n")
    assert cli.parse_config_file(str(cfg)) == {'min_fan_in': '3'}


def test_parse_config_file_malformed_line_exits(tmp_path, capsys):
    cfg = tmp_path / "params.cfg"
    cfg.write_text("this line has no separator\n")
    with pytest.raises(SystemExit) as exc_info:
        cli.parse_config_file(str(cfg))
    assert exc_info.value.code == 1
    assert "expected 'key: value'" in capsys.readouterr().err


def test_parse_config_file_missing_file_raises():
    with pytest.raises(FileNotFoundError):
        cli.parse_config_file("/no/such/file.cfg")


# ── _coerce ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('raw', ['true', 'Yes', 'ON', '1'])
def test_coerce_bool_true_variants(raw):
    assert cli._coerce('show_graphs', raw, bool, 'params.cfg') is True


@pytest.mark.parametrize('raw', ['false', 'No', 'OFF', '0'])
def test_coerce_bool_false_variants(raw):
    assert cli._coerce('show_graphs', raw, bool, 'params.cfg') is False


def test_coerce_bool_invalid_exits(capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli._coerce('show_graphs', 'maybe', bool, 'params.cfg')
    assert exc_info.value.code == 1
    assert "must be one of" in capsys.readouterr().err


def test_coerce_int_valid():
    assert cli._coerce('dag_size', '9', int, 'params.cfg') == 9


def test_coerce_int_invalid_exits(capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli._coerce('dag_size', 'nine', int, 'params.cfg')
    assert exc_info.value.code == 1
    assert "must be an integer" in capsys.readouterr().err


def test_coerce_float_valid():
    assert cli._coerce('status_interval', '2.5', float, 'params.cfg') == 2.5


def test_coerce_float_invalid_exits(capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli._coerce('status_interval', 'soon', float, 'params.cfg')
    assert exc_info.value.code == 1
    assert "must be a number" in capsys.readouterr().err


def test_coerce_str_passthrough():
    assert cli._coerce('gate_assignment', 'all', str, 'params.cfg') == 'all'


# ── apply_config_file ─────────────────────────────────────────────────────

def test_apply_config_file_cli_overrides_file(tmp_path):
    cfg = tmp_path / "params.cfg"
    cfg.write_text("num_gates: 3-5\n")
    args = make_args(config=str(cfg), num_gates=(4, 4), db_name='foo.db')

    cli.apply_config_file(args, cli.GENERATE_CIRCUITS_DEFAULTS, cli.GENERATE_CIRCUITS_TYPES, positional=('db_name',))

    assert args.num_gates == (4, 4)


def test_apply_config_file_fills_from_file_when_cli_unset(tmp_path):
    cfg = tmp_path / "params.cfg"
    cfg.write_text("num_gates: 3-5\nmin_fan_in: 3\n")
    args = make_args(config=str(cfg), db_name='foo.db')

    cli.apply_config_file(args, cli.GENERATE_CIRCUITS_DEFAULTS, cli.GENERATE_CIRCUITS_TYPES, positional=('db_name',))

    assert args.num_gates == (3, 5)
    assert args.min_fan_in == 3


def test_apply_config_file_falls_back_to_hardcoded_defaults(tmp_path):
    # Called the way cmd_generate_circuits calls it: db_name is an ordinary (optional) default,
    # not a required positional, so it too falls back to its default when left unset.
    args = make_args()  # no --config, nothing set on the command line

    cli.apply_config_file(args, cli.GENERATE_CIRCUITS_DEFAULTS, cli.GENERATE_CIRCUITS_TYPES)

    for name, default in cli.GENERATE_CIRCUITS_DEFAULTS.items():
        assert getattr(args, name) == default


def test_apply_config_file_missing_positional_exits(capsys):
    args = make_args()  # no db_name, no config

    with pytest.raises(SystemExit) as exc_info:
        cli.apply_config_file(args, cli.GENERATE_CIRCUITS_DEFAULTS, cli.GENERATE_CIRCUITS_TYPES, positional=('db_name',))

    assert exc_info.value.code == 1
    assert "db_name" in capsys.readouterr().err


def test_apply_config_file_positional_from_config(tmp_path):
    cfg = tmp_path / "params.cfg"
    cfg.write_text("db_name: circuits.db\n")
    args = make_args(config=str(cfg))

    cli.apply_config_file(args, cli.GENERATE_CIRCUITS_DEFAULTS, cli.GENERATE_CIRCUITS_TYPES, positional=('db_name',))

    assert args.db_name == 'circuits.db'


def test_apply_config_file_warns_on_unrecognized_key(tmp_path, capsys):
    cfg = tmp_path / "params.cfg"
    cfg.write_text("gate_assingment: all\n")  # typo
    args = make_args(config=str(cfg), db_name='foo.db')

    cli.apply_config_file(args, cli.GENERATE_CIRCUITS_DEFAULTS, cli.GENERATE_CIRCUITS_TYPES, positional=('db_name',))

    assert "Warning: unrecognized key 'gate_assingment'" in capsys.readouterr().err


def test_apply_config_file_type_coercion(tmp_path):
    cfg = tmp_path / "params.cfg"
    cfg.write_text("max_nodes: 9\nshow_graphs: true\nnum_inputs: 3\nnum_gates: 2-5\n")
    args = make_args(config=str(cfg), db_name='foo.db')

    cli.apply_config_file(args, cli.GENERATE_CIRCUITS_DEFAULTS, cli.GENERATE_CIRCUITS_TYPES, positional=('db_name',))

    assert args.max_nodes == 9 and isinstance(args.max_nodes, int)
    assert args.num_inputs == (3, 3)
    assert args.num_gates == (2, 5)
    assert args.show_graphs is True


def test_apply_config_file_bad_value_in_file_exits(tmp_path, capsys):
    cfg = tmp_path / "params.cfg"
    cfg.write_text("max_nodes: nine\n")
    args = make_args(config=str(cfg), db_name='foo.db')

    with pytest.raises(SystemExit) as exc_info:
        cli.apply_config_file(args, cli.GENERATE_CIRCUITS_DEFAULTS, cli.GENERATE_CIRCUITS_TYPES, positional=('db_name',))

    assert exc_info.value.code == 1
    assert "must be an integer" in capsys.readouterr().err


def test_apply_config_file_missing_config_file_exits(tmp_path, capsys):
    args = make_args(config=str(tmp_path / "missing.cfg"), db_name='foo.db')

    with pytest.raises(SystemExit) as exc_info:
        cli.apply_config_file(args, cli.GENERATE_CIRCUITS_DEFAULTS, cli.GENERATE_CIRCUITS_TYPES, positional=('db_name',))

    assert exc_info.value.code == 1
    assert "Error reading config file" in capsys.readouterr().err


def test_defaults_and_types_are_consistent():
    """Every default parameter (plus db_name) must have a known type, or
    apply_config_file/_coerce will KeyError when a config file sets it."""
    assert set(cli.GENERATE_CIRCUITS_DEFAULTS) <= set(cli.GENERATE_CIRCUITS_TYPES)
    assert 'db_name' in cli.GENERATE_CIRCUITS_TYPES


# ── cmd_generate_circuits ──────────────────────────────────────────────────

def test_cmd_generate_circuits_rejects_bad_gate_assignment(tmp_path, capsys):
    cfg = tmp_path / "params.cfg"
    cfg.write_text("gate_assignment: bogus\n")
    args = make_args(config=str(cfg), db_name=str(tmp_path / 'circuits.db'))

    with pytest.raises(SystemExit) as exc_info:
        cli.cmd_generate_circuits(args)

    assert exc_info.value.code == 1
    assert "gate_assignment" in capsys.readouterr().err


def test_cmd_generate_circuits_creates_new_db_and_calls_generate_circuits(tmp_path, monkeypatch):
    db_path = tmp_path / "new_circuits.db"
    assert not db_path.exists()

    created = {}
    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: created.setdefault('path', p))
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())

    calls = {}
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: calls.update(kw))

    args = make_args(db_name=str(db_path), num_inputs=(2, 5), num_gates=(3, 5), max_nodes=9, min_fan_in=3)
    cli.cmd_generate_circuits(args)

    assert created['path'] == str(db_path)
    assert calls['num_sources'] == (2, 5)
    assert calls['num_gates'] == (3, 5)
    assert calls['max_nodes'] == 9
    assert calls['min_num_inputs'] == 3
    assert calls['gate_assignment'] == 'random'   # default
    assert calls['not_gates'] == 'none'           # default
    assert calls['display_circuits'] is False     # default
    assert calls['status_interval'] == 10.0       # default
    assert isinstance(calls['db'], FakeDB)


def test_cmd_generate_circuits_overwrite_existing_db(tmp_path, monkeypatch):
    db_path = tmp_path / "circuits.db"
    db_path.write_bytes(b"old contents")

    monkeypatch.setattr('builtins.input', lambda prompt: 'o')

    removed = []
    monkeypatch.setattr(cli.os, 'remove', lambda p: removed.append(p))

    created = []
    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: created.append(p))
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: None)

    args = make_args(db_name=str(db_path))
    cli.cmd_generate_circuits(args)

    assert removed == [str(db_path)]
    assert created == [str(db_path)]


def test_cmd_generate_circuits_quit_when_db_exists(tmp_path, monkeypatch, capsys):
    db_path = tmp_path / "circuits.db"
    db_path.write_bytes(b"old contents")

    monkeypatch.setattr('builtins.input', lambda prompt: 'q')

    def fail_if_called(**kw):
        pytest.fail("generate_circuits_in_ranges should not be called when the user quits")
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', fail_if_called)

    args = make_args(db_name=str(db_path))
    with pytest.raises(SystemExit) as exc_info:
        cli.cmd_generate_circuits(args)

    assert exc_info.value.code == 1
    assert "Quitting" in capsys.readouterr().out
    assert db_path.read_bytes() == b"old contents"  # left untouched


def test_cmd_generate_circuits_if_exists_insert_skips_prompt(tmp_path, monkeypatch):
    db_path = tmp_path / "circuits.db"
    db_path.write_bytes(b"old contents")

    def fail_if_called(prompt):
        pytest.fail("input() should not be called when --if-exists is given")
    monkeypatch.setattr('builtins.input', fail_if_called)

    removed = []
    monkeypatch.setattr(cli.os, 'remove', lambda p: removed.append(p))
    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: None)
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: None)

    args = make_args(db_name=str(db_path), if_exists='insert')
    cli.cmd_generate_circuits(args)

    assert removed == []
    assert db_path.read_bytes() == b"old contents"  # left untouched, not overwritten


def test_cmd_generate_circuits_if_exists_overwrite_skips_prompt(tmp_path, monkeypatch):
    db_path = tmp_path / "circuits.db"
    db_path.write_bytes(b"old contents")

    def fail_if_called(prompt):
        pytest.fail("input() should not be called when --if-exists is given")
    monkeypatch.setattr('builtins.input', fail_if_called)

    removed = []
    monkeypatch.setattr(cli.os, 'remove', lambda p: removed.append(p))
    created = []
    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: created.append(p))
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: None)

    args = make_args(db_name=str(db_path), if_exists='overwrite')
    cli.cmd_generate_circuits(args)

    assert removed == [str(db_path)]
    assert created == [str(db_path)]


def test_cmd_generate_circuits_if_exists_rejects_bad_value(tmp_path, capsys):
    args = make_args(db_name=str(tmp_path / 'circuits.db'), if_exists='bogus')

    with pytest.raises(SystemExit) as exc_info:
        cli.cmd_generate_circuits(args)

    assert exc_info.value.code == 1
    assert "if_exists" in capsys.readouterr().err


@pytest.mark.parametrize('interval', [0, -1.5])
def test_cmd_generate_circuits_rejects_non_positive_status_interval(tmp_path, capsys, interval):
    args = make_args(db_name=str(tmp_path / 'circuits.db'), status_interval=interval)

    with pytest.raises(SystemExit) as exc_info:
        cli.cmd_generate_circuits(args)

    assert exc_info.value.code == 1
    assert "status_interval" in capsys.readouterr().err


def test_cmd_generate_circuits_reports_nauty_setup_error(tmp_path, monkeypatch, capsys):
    db_path = tmp_path / "circuits.db"

    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: None)
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())

    def raise_bad_nauty_dir(**kw):
        raise NotADirectoryError("bad nauty dir")
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', raise_bad_nauty_dir)

    args = make_args(db_name=str(db_path), nauty_dir='/bad/dir')

    with pytest.raises(SystemExit) as exc_info:
        cli.cmd_generate_circuits(args)

    assert exc_info.value.code == 1
    assert "nauty setup problem" in capsys.readouterr().err


def _clock(monkeypatch, *readings):
    """Make cli's time.perf_counter return `readings`, in order."""
    values = iter(readings)
    monkeypatch.setattr(cli.time, 'perf_counter', lambda: next(values))


def test_cmd_generate_circuits_reports_run_time_and_database_size(tmp_path, monkeypatch, capsys):
    db_path = tmp_path / "circuits.sqlite"
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: None)
    _clock(monkeypatch, 100.0, 165.0)

    cli.cmd_generate_circuits(make_args(db_name=str(db_path)))

    size = cli._format_size(db_path.stat().st_size)
    assert capsys.readouterr().out.splitlines()[-1] == f"Finished in 1m 05s; {db_path} is {size}"


def test_cmd_generate_circuits_reports_the_resolved_path_of_an_at_name(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: None)

    cli.cmd_generate_circuits(make_args(db_name='@reported.sqlite'))

    assert str(tmp_path / 'user_dbs' / 'reported.sqlite') in capsys.readouterr().out


def test_cmd_generate_circuits_dry_run_reports_run_time_only(monkeypatch, capsys):
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: None)
    _clock(monkeypatch, 5.0, 7.5)

    cli.cmd_generate_circuits(make_args(dry_run=True))

    assert capsys.readouterr().out.splitlines()[-1] == "Finished in 2.5s (dry run: no database written)"


def test_cmd_generate_circuits_without_a_database_file_reports_run_time_only(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: None)
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: None)
    _clock(monkeypatch, 0.0, 3725.0)

    cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "never_written.sqlite")))

    assert capsys.readouterr().out.splitlines()[-1] == "Finished in 1h 02m 05s"


@pytest.mark.parametrize("seconds, text", [
    (0.04, "0.0s"), (4.25, "4.2s"), (59.9, "59.9s"), (60, "1m 00s"), (187.4, "3m 07s"),
    (3599.6, "1h 00m 00s"), (7509, "2h 05m 09s"),
])
def test_format_duration(seconds, text):
    assert cli._format_duration(seconds) == text


@pytest.mark.parametrize("num_bytes, text", [
    (0, "0 B"), (1023, "1023 B"), (1024, "1.0 KB"), (24576, "24.0 KB"),
    (int(4.4 * 1024 ** 2), "4.4 MB"), (3 * 1024 ** 3, "3.0 GB"), (2048 * 1024 ** 4, "2048.0 TB"),
])
def test_format_size(num_bytes, text):
    assert cli._format_size(num_bytes) == text


# ── cmd_layout ──────────────────────────────────────────────────────────────

def test_cmd_layout_missing_file_exits(tmp_path, capsys):
    missing = tmp_path / "no_such.pkl"
    args = argparse.Namespace(pkl_file=str(missing))

    with pytest.raises(SystemExit) as exc_info:
        cli.cmd_layout(args)

    assert exc_info.value.code == 1
    assert "Error:" in capsys.readouterr().err


def test_cmd_layout_success(tmp_path, monkeypatch, capsys):
    import pickle
    pkl_path = tmp_path / "circuit.pkl"
    with open(pkl_path, 'wb') as f:
        pickle.dump({"fake": "graph"}, f)

    monkeypatch.setattr(cli, 'circuit_to_expression', lambda graph: "a*b")
    fake_diagram = MagicMock()
    monkeypatch.setattr(cli, 'layout_circuit', lambda graph: fake_diagram)

    args = argparse.Namespace(pkl_file=str(pkl_path))
    cli.cmd_layout(args)

    assert "a*b" in capsys.readouterr().out
    fake_diagram.draw.assert_called_once()


# ── main() end-to-end ────────────────────────────────────────────────────────

def test_main_generate_circuits_merges_config_and_cli(tmp_path, monkeypatch):
    cfg = tmp_path / "params.cfg"
    cfg.write_text("num_gates: 3-5\nmin_fan_in: 3\ngate_assignment: all\nstatus_interval: 30\n")
    db_path = tmp_path / "circuits.db"

    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: None)
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())

    calls = {}
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: calls.update(kw))

    monkeypatch.setattr(sys, 'argv', [
        'rysy_dl', 'generate-circuits', str(db_path),
        '--config', str(cfg), '--num-gates', '4', '--num-inputs', '2-3', '--max-nodes', '6',
    ])

    cli.main()

    assert calls['num_gates'] == (4, 4)         # CLI overrides file
    assert calls['num_sources'] == (2, 3)
    assert calls['max_nodes'] == 6
    assert calls['min_num_inputs'] == 3         # from file
    assert calls['gate_assignment'] == 'all'    # from file
    assert calls['status_interval'] == 30.0     # from file
    assert calls['display_circuits'] is False        # hardcoded default


# ── view-circuits filters ─────────────────────────────────────────────────

def test_int_or_range_single_value():
    assert cli._int_or_range('3') == 3


def test_int_or_range_range():
    assert cli._int_or_range('2-5') == (2, 5)


@pytest.mark.parametrize('text', ['', 'x', '2-', '-5', '2-x', '1-2-3'])
def test_int_or_range_rejects_malformed(text):
    with pytest.raises(argparse.ArgumentTypeError):
        cli._int_or_range(text)


def test_view_circuits_parses_filter_options(monkeypatch):
    received = []
    monkeypatch.setattr(cli, 'cmd_view_circuits', received.append)
    monkeypatch.setattr(sys, 'argv', ['rysy_dl', 'view-circuits', 'foo.db', '--num-inputs', '2-4',
                                      '--depth', '3', '--max-shared-subcircuit-depth', '0',
                                      '--num-gates-core', '3-4', '--num-gates-total', '5'])

    cli.main()

    args = received[0]
    assert args.num_inputs == (2, 4)
    assert args.depth == 3
    assert args.max_shared_subcircuit_depth == 0
    assert args.num_gates_core == (3, 4)
    assert args.num_gates_total == 5
    given = {'num_inputs', 'depth', 'max_shared_subcircuit_depth', 'num_gates_core', 'num_gates_total'}
    for name in cli.VIEW_CIRCUITS_FILTERS.keys() - given:
        assert getattr(args, name) is None


def test_view_circuits_id_with_filter_exits(capsys):
    args = argparse.Namespace(db_name='foo.db', id=3,
                              **{name: None for name in cli.VIEW_CIRCUITS_FILTERS})
    args.num_gates_core = 4

    with pytest.raises(SystemExit) as exc_info:
        cli.cmd_view_circuits(args)

    assert exc_info.value.code == 1
    assert "--id can't be combined" in capsys.readouterr().err


def test_view_circuits_shows_each_matching_circuit_with_id_in_title_prefix(tmp_path, monkeypatch):
    import networkx as nx
    from rysy_dl import circuit_database

    db_path = str(tmp_path / "circuits.sqlite")
    circuit_database.create(db_path)
    with circuit_database.CircuitDatabase(db_path) as db:
        for num_inputs in (2, 3, 3):
            graph = nx.DiGraph()
            graph.add_nodes_from(range(num_inputs), gate='src')
            graph.add_node(num_inputs, gate='AND')
            graph.add_edges_from((source, num_inputs) for source in range(num_inputs))
            db.add(graph)

    mock_display = MagicMock()
    mock_display.show_netlist.return_value = False  # never quit early
    # cmd_view_circuits imports the display module when it runs; patch what that import finds.
    import rysy_dl
    monkeypatch.setattr(rysy_dl, 'circuit_generator_display', mock_display, raising=False)
    monkeypatch.setitem(sys.modules, 'rysy_dl.circuit_generator_display', mock_display)
    args = argparse.Namespace(db_name=db_path, id=None,
                              **{name: None for name in cli.VIEW_CIRCUITS_FILTERS})
    args.num_inputs = 3

    cli.cmd_view_circuits(args)

    title_prefixes = [call.kwargs['title_prefix'] for call in mock_display.show_netlist.call_args_list]
    assert title_prefixes == ['id=2', 'id=3']


def test_generate_circuits_parses_not_gates_option(monkeypatch):
    received = []
    monkeypatch.setattr(cli, 'cmd_generate_circuits', received.append)
    monkeypatch.setattr(sys, 'argv', ['rysy_dl', 'generate-circuits', 'foo.db', '--not-gates', 'random'])

    cli.main()

    assert received[0].not_gates == 'random'


def test_cmd_generate_circuits_passes_not_gates_through(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: None)
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())
    calls = {}
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: calls.update(kw))

    cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db"), not_gates='random'))

    assert calls['not_gates'] == 'random'


def test_generate_circuits_parses_output_connections_option(monkeypatch):
    received = []
    monkeypatch.setattr(cli, 'cmd_generate_circuits', received.append)
    monkeypatch.setattr(sys, 'argv', ['rysy_dl', 'generate-circuits', 'foo.db', '--output-connections', 'any'])

    cli.main()

    assert received[0].output_connections == 'any'


def test_cmd_generate_circuits_passes_output_connections_through(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: None)
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())
    calls = {}
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: calls.update(kw))

    cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db"), output_connections='any'))

    assert calls['output_connections'] == 'any'


def test_cmd_generate_circuits_output_connections_defaults_to_sinks(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: None)
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())
    calls = {}
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: calls.update(kw))

    cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db")))

    assert calls['output_connections'] == 'sinks'


def test_cmd_generate_circuits_rejects_invalid_output_connections_from_config(tmp_path, capsys):
    config = tmp_path / "gen.cfg"
    config.write_text("output_connections: some\n")

    with pytest.raises(SystemExit):
        cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db"), config=str(config)))

    assert "'output_connections' must be one of" in capsys.readouterr().err


def test_cmd_generate_circuits_reject_redundant_inputs_adds_filter(tmp_path, monkeypatch):
    from rysy_dl.circuit_generator import DEFAULT_ALL_GATE_ASSIGNMENT_FILTERS
    from rysy_dl.circuit_filters import no_redundant_gate_inputs
    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: None)
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())
    calls = {}
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: calls.update(kw))

    cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db"), gate_assignment='all',
                                        reject_redundant_inputs=True))

    assert calls['circuit_filters'] == DEFAULT_ALL_GATE_ASSIGNMENT_FILTERS + (no_redundant_gate_inputs,)


def test_cmd_generate_circuits_without_reject_redundant_inputs_uses_default_filters(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: None)
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())
    calls = {}
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: calls.update(kw))

    cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db"), gate_assignment='all'))

    assert calls['circuit_filters'] is None


def test_cmd_generate_circuits_reject_redundant_inputs_requires_all_gate_assignment(tmp_path, capsys):
    with pytest.raises(SystemExit):
        cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db"), gate_assignment='and-only',
                                            reject_redundant_inputs=True))

    assert "requires gate_assignment 'all'" in capsys.readouterr().err


def test_cmd_generate_circuits_rejects_invalid_not_gates_from_config(tmp_path, capsys):
    config = tmp_path / "gen.cfg"
    config.write_text("not_gates: sometimes\n")

    with pytest.raises(SystemExit):
        cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db"), config=str(config)))

    assert "'not_gates' must be one of" in capsys.readouterr().err


# ── --num-inputs / --num-gates / --max-nodes ─────────────────────────────────

@pytest.mark.parametrize('text, expected', [('3', (3, 3)), ('2-5', (2, 5)), ('4-4', (4, 4))])
def test_int_range_parses_single_values_and_ranges(text, expected):
    assert cli._int_range(text) == expected


@pytest.mark.parametrize('text', ['x', '2-', '5-2', '2-x'])
def test_int_range_rejects_bad_ranges(text):
    with pytest.raises(argparse.ArgumentTypeError):
        cli._int_range(text)


def test_apply_config_file_bad_range_in_file_exits(tmp_path, capsys):
    cfg = tmp_path / "params.cfg"
    cfg.write_text("num_inputs: 5-2\n")
    args = make_args(config=str(cfg), db_name='foo.db')

    with pytest.raises(SystemExit) as exc_info:
        cli.apply_config_file(args, cli.GENERATE_CIRCUITS_DEFAULTS, cli.GENERATE_CIRCUITS_TYPES, positional=('db_name',))

    assert exc_info.value.code == 1
    assert "num_inputs" in capsys.readouterr().err


def test_main_rejects_bad_num_inputs_on_command_line(monkeypatch, capsys):
    monkeypatch.setattr(sys, 'argv', ['rysy_dl', 'generate-circuits', 'foo.db', '--num-inputs', '5-2'])

    with pytest.raises(SystemExit) as exc_info:
        cli.main()

    assert exc_info.value.code == 2  # argparse usage error
    assert "--num-inputs" in capsys.readouterr().err


@pytest.mark.parametrize('overrides, message', [
    (dict(num_inputs=(0, 3)), "'num_inputs' must be at least 1"),
    (dict(num_gates=(0, 3)), "'num_gates' must be at least 1"),
    (dict(max_nodes=1), "'max_nodes' must be at least 2"),
])
def test_cmd_generate_circuits_rejects_out_of_range_sizes(tmp_path, capsys, overrides, message):
    with pytest.raises(SystemExit) as exc_info:
        cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / 'c.db'), **overrides))

    assert exc_info.value.code == 1
    assert message in capsys.readouterr().err


def test_cmd_generate_circuits_rejects_empty_plan_before_touching_db(tmp_path, monkeypatch, capsys):
    # 3+ inputs and 3+ gates can't fit in 5 nodes.
    def fail(*args, **kwargs):
        pytest.fail("the database should not be created")
    monkeypatch.setattr(cli.circuit_database, 'create', fail)

    with pytest.raises(SystemExit) as exc_info:
        cli.cmd_generate_circuits(make_args(
            db_name=str(tmp_path / 'c.db'), num_inputs=(3, 4), num_gates=(3, 4), max_nodes=5))

    assert exc_info.value.code == 1
    assert "no circuits have 3-4 inputs and 3-4 gates with at most 5 nodes" in capsys.readouterr().err
    assert not (tmp_path / 'c.db').exists()


def test_cmd_generate_circuits_dry_run_passes_ranges_without_db(monkeypatch):
    calls = {}
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: calls.update(kw))

    cli.cmd_generate_circuits(make_args(dry_run=True, num_inputs=(2, 3), num_gates=(3, 3)))

    assert calls['db'] is None and calls['dry_run'] is True
    assert calls['num_sources'] == (2, 3) and calls['num_gates'] == (3, 3)


# ── upgrade-db ───────────────────────────────────────────────────────────────

def test_upgrade_db_reports_each_database(tmp_path, monkeypatch, capsys):
    upgraded = {'old.sqlite': ['re-encoded 7 graphs compactly', 'added the query index'], 'new.sqlite': []}
    monkeypatch.setattr(cli.circuit_database, 'upgrade', lambda path: upgraded[os.path.basename(path)])
    monkeypatch.setattr(sys, 'argv', ['rysy_dl', 'upgrade-db', 'old.sqlite', 'new.sqlite'])

    cli.main()

    out = capsys.readouterr().out
    assert 'old.sqlite: re-encoded 7 graphs compactly; added the query index' in out
    assert 'new.sqlite: already up to date' in out


def test_upgrade_db_missing_file_exits_after_trying_the_rest(tmp_path, monkeypatch, capsys):
    def upgrade(path):
        if 'missing' in path:
            raise FileNotFoundError(f"Circuit database not found: {path}")
        return []
    monkeypatch.setattr(cli.circuit_database, 'upgrade', upgrade)
    monkeypatch.setattr(sys, 'argv', ['rysy_dl', 'upgrade-db', 'missing.sqlite', 'ok.sqlite'])

    with pytest.raises(SystemExit) as exc_info:
        cli.main()

    assert exc_info.value.code == 1
    captured = capsys.readouterr()
    assert 'missing.sqlite' in captured.err
    assert 'ok.sqlite: already up to date' in captured.out


# ── edge limits ───────────────────────────────────────────────────────────────


def test_generate_circuits_parses_edge_limit_options(monkeypatch):
    received = []
    monkeypatch.setattr(cli, 'cmd_generate_circuits', received.append)
    monkeypatch.setattr(sys, 'argv', ['rysy_dl', 'generate-circuits', 'foo.db',
                                      '--max-edges', '12', '--max-extra-edges', '2'])

    cli.main()

    assert received[0].max_edges == 12
    assert received[0].max_extra_edges == 2


def test_cmd_generate_circuits_passes_edge_limits_through(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: None)
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())
    calls = {}
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: calls.update(kw))

    cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db"), max_edges=12, max_extra_edges=2))

    assert calls['max_edges'] == 12
    assert calls['max_extra_edges'] == 2


def test_cmd_generate_circuits_edge_limits_default_to_none(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: None)
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())
    calls = {}
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: calls.update(kw))

    cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db")))

    assert calls['max_edges'] is None
    assert calls['max_extra_edges'] is None


def test_cmd_generate_circuits_edge_limits_from_config(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: None)
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())
    calls = {}
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: calls.update(kw))
    config = tmp_path / "gen.cfg"
    config.write_text("max_edges: 13\nmax-extra-edges: 3\n")

    cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db"), config=str(config)))

    assert calls['max_edges'] == 13
    assert calls['max_extra_edges'] == 3


@pytest.mark.parametrize("name, value, message", [
    ('max_edges', 0, "'max_edges' must be at least 1"),
    ('max_extra_edges', -1, "'max_extra_edges' must be at least 0"),
])
def test_cmd_generate_circuits_rejects_bad_edge_limits(tmp_path, capsys, name, value, message):
    with pytest.raises(SystemExit):
        cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db"), **{name: value}))

    assert message in capsys.readouterr().err


# ── workers ───────────────────────────────────────────────────────────────────


def test_generate_circuits_parses_workers_option(monkeypatch):
    received = []
    monkeypatch.setattr(cli, 'cmd_generate_circuits', received.append)
    monkeypatch.setattr(sys, 'argv', ['rysy_dl', 'generate-circuits', 'foo.db', '--workers', '6'])

    cli.main()

    assert received[0].workers == 6


@pytest.mark.parametrize("given, expected", [(None, 1), (0, 0), (6, 6)])
def test_cmd_generate_circuits_passes_workers_through(tmp_path, monkeypatch, given, expected):
    monkeypatch.setattr(cli.circuit_database, 'create', lambda p: None)
    monkeypatch.setattr(cli.circuit_database, 'CircuitDatabase', lambda p: FakeDB())
    calls = {}
    monkeypatch.setattr(cli, 'generate_circuits_in_ranges', lambda **kw: calls.update(kw))

    cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db"), workers=given))

    assert calls['workers'] == expected


def test_cmd_generate_circuits_rejects_negative_workers(tmp_path, capsys):
    with pytest.raises(SystemExit):
        cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db"), workers=-2))

    assert "'workers' must be 0 (one per CPU) or more" in capsys.readouterr().err


def test_cmd_generate_circuits_rejects_workers_with_show_graphs(tmp_path, capsys):
    with pytest.raises(SystemExit):
        cli.cmd_generate_circuits(make_args(db_name=str(tmp_path / "c.db"), workers=4, show_graphs=True))

    assert "'show_graphs' needs workers 1" in capsys.readouterr().err


def test_importing_the_cli_does_not_start_a_gui():
    """Every generate-circuits --workers process imports the CLI module; matplotlib's GUI (a Dock
    icon per process on macOS) must not come with it."""
    import subprocess
    # pyplot itself may be imported (schemdraw does), which is harmless; creating a figure is
    # what makes the process a GUI app.
    code = ("import sys, rysy_dl.cli; "
            "plt = sys.modules.get('matplotlib.pyplot'); "
            "print('rysy_dl.circuit_generator_display' in sys.modules, bool(plt and plt.get_fignums()))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.split() == ['False', 'False']


# ── select-circuits ──────────────────────────────────────────────────────────

def _make_and_tree_db(path, input_counts):
    """Write a database at `path` holding one AND tree (every source into one AND gate) per entry
    of `input_counts`, in that order."""
    import networkx as nx
    from rysy_dl import circuit_database

    circuit_database.create(str(path))
    with circuit_database.CircuitDatabase(str(path)) as db:
        for num_inputs in input_counts:
            graph = nx.DiGraph()
            graph.add_nodes_from(range(num_inputs), gate='src')
            graph.add_node(num_inputs, gate='AND')
            graph.add_edges_from((source, num_inputs) for source in range(num_inputs))
            db.add(graph)


def _input_counts(path):
    from rysy_dl import circuit_database
    with circuit_database.CircuitDatabase(str(path), read_only=True) as db:
        return [entry['num_inputs'] for entry in db.iterate()]


def select_args(db_name, **overrides):
    """A Namespace as argparse builds for select-circuits with only db_name given, plus `overrides`."""
    args = argparse.Namespace(db_name=str(db_name), source=None, netlist_filter=None, if_exists=None,
                              max_circuits=None, seed=None,
                              **{name: None for name in cli.VIEW_CIRCUITS_FILTERS})
    for name, value in overrides.items():
        setattr(args, name, value)
    return args


def test_netlist_filters_are_the_public_functions_of_circuit_filters():
    from rysy_dl import circuit_filters
    assert cli.NETLIST_FILTERS['balanced_gate_mix'] is circuit_filters.balanced_gate_mix
    assert 'no_redundant_gate_inputs' in cli.NETLIST_FILTERS
    assert 'Counter' not in cli.NETLIST_FILTERS             # imported, not defined there
    assert '_subexpression_truth_tables' not in cli.NETLIST_FILTERS


def test_select_circuits_parses_options(monkeypatch):
    received = []
    monkeypatch.setattr(cli, 'cmd_select_circuits', received.append)
    monkeypatch.setattr(sys, 'argv', ['rysy_dl', 'select-circuits', 'q.sqlite', '--source', '@big.sqlite',
                                      '--num-inputs', '3', '--num-gates-core', '3-4',
                                      '--netlist-filter', 'balanced_gate_mix',
                                      '--netlist-filter', 'balanced-truth-table',
                                      '--if-exists', 'overwrite'])

    cli.main()

    args = received[0]
    assert args.db_name == 'q.sqlite'
    assert args.source == '@big.sqlite'
    assert args.num_inputs == 3
    assert args.num_gates_core == (3, 4)
    assert args.netlist_filter == ['balanced_gate_mix', 'balanced_truth_table']
    assert args.if_exists == 'overwrite'


def test_select_circuits_rejects_unknown_netlist_filter(monkeypatch, capsys):
    monkeypatch.setattr(sys, 'argv', ['rysy_dl', 'select-circuits', 'q.sqlite', '--netlist-filter', 'bogus'])

    with pytest.raises(SystemExit) as exc_info:
        cli.main()

    assert exc_info.value.code == 2
    err = capsys.readouterr().err
    assert "unknown netlist filter 'bogus'" in err
    assert 'balanced_gate_mix' in err


def test_cmd_select_circuits_writes_matching_circuits(tmp_path, monkeypatch, capsys):
    source, dest = tmp_path / "big.sqlite", tmp_path / "q.sqlite"
    _make_and_tree_db(source, [2, 3, 4, 3])
    # Stand-in for a circuit_filters function: keep only the second 3-input circuit.
    calls = []
    monkeypatch.setitem(cli.NETLIST_FILTERS, 'second_only', lambda n: calls.append(n) or len(calls) == 2)

    cli.cmd_select_circuits(select_args(dest, source=str(source), num_inputs=3, netlist_filter=['second_only']))

    assert _input_counts(dest) == [3]
    assert len(calls) == 2
    out = capsys.readouterr().out
    assert "Added 1 circuits" in out
    assert "2 circuits in" in out and "match the column filters" in out
    assert "1 of them passed every netlist filter" in out
    assert "seed" not in out
    assert _input_counts(source) == [2, 3, 4, 3]


def test_cmd_select_circuits_overwrite_replaces_existing_db(tmp_path):
    source, dest = tmp_path / "big.sqlite", tmp_path / "q.sqlite"
    _make_and_tree_db(source, [2, 3, 4])
    _make_and_tree_db(dest, [5])

    cli.cmd_select_circuits(select_args(dest, source=str(source), num_inputs=(3, 4), if_exists='overwrite'))

    assert _input_counts(dest) == [3, 4]


def test_cmd_select_circuits_insert_keeps_existing_circuits(tmp_path):
    source, dest = tmp_path / "big.sqlite", tmp_path / "q.sqlite"
    _make_and_tree_db(source, [2, 3, 4])
    _make_and_tree_db(dest, [5])

    cli.cmd_select_circuits(select_args(dest, source=str(source), num_inputs=2, if_exists='insert'))

    assert _input_counts(dest) == [5, 2]


def test_cmd_select_circuits_never_overwrites_its_source(tmp_path, capsys):
    source = tmp_path / "big.sqlite"
    _make_and_tree_db(source, [2, 3, 4])

    with pytest.raises(SystemExit) as exc_info:
        cli.cmd_select_circuits(select_args(source, source=str(source), if_exists='overwrite'))

    assert exc_info.value.code == 1
    assert "is the source database" in capsys.readouterr().err
    assert _input_counts(source) == [2, 3, 4]


def test_cmd_select_circuits_missing_source_exits_without_creating_dest(tmp_path, capsys):
    dest = tmp_path / "q.sqlite"

    with pytest.raises(SystemExit) as exc_info:
        cli.cmd_select_circuits(select_args(dest, source=str(tmp_path / "missing.sqlite")))

    assert exc_info.value.code == 1
    assert "not found" in capsys.readouterr().err
    assert not dest.exists()


def test_cmd_select_circuits_warns_when_nothing_passes(tmp_path, capsys):
    source, dest = tmp_path / "big.sqlite", tmp_path / "q.sqlite"
    _make_and_tree_db(source, [2, 3])

    cli.cmd_select_circuits(select_args(dest, source=str(source), num_inputs=9))

    assert _input_counts(dest) == []
    assert "no circuits passed the filters" in capsys.readouterr().err


def test_select_circuits_parses_sampling_options(monkeypatch):
    received = []
    monkeypatch.setattr(cli, 'cmd_select_circuits', received.append)
    monkeypatch.setattr(sys, 'argv', ['rysy_dl', 'select-circuits', 'q.sqlite', '--max-circuits', '5', '--seed', '7'])

    cli.main()

    assert received[0].max_circuits == 5
    assert received[0].seed == 7


@pytest.mark.parametrize("value", ['0', '-3', 'many'])
def test_select_circuits_rejects_bad_max_circuits(monkeypatch, capsys, value):
    monkeypatch.setattr(sys, 'argv', ['rysy_dl', 'select-circuits', 'q.sqlite', '--max-circuits', value])

    with pytest.raises(SystemExit) as exc_info:
        cli.main()

    assert exc_info.value.code == 2
    assert '--max-circuits' in capsys.readouterr().err


def test_cmd_select_circuits_seed_needs_max_circuits(tmp_path, capsys):
    source, dest = tmp_path / "big.sqlite", tmp_path / "q.sqlite"
    _make_and_tree_db(source, [2, 3])

    with pytest.raises(SystemExit) as exc_info:
        cli.cmd_select_circuits(select_args(dest, source=str(source), seed=4))

    assert exc_info.value.code == 1
    assert "--seed is only used with --max-circuits" in capsys.readouterr().err
    assert not dest.exists()


def test_cmd_select_circuits_reports_the_seed_it_chose(tmp_path, capsys):
    source = tmp_path / "big.sqlite"
    _make_and_tree_db(source, range(2, 22))

    cli.cmd_select_circuits(select_args(tmp_path / "a.sqlite", source=str(source), max_circuits=4))
    out = capsys.readouterr().out
    seed = int(out.split("--seed ")[1].split()[0])
    cli.cmd_select_circuits(select_args(tmp_path / "b.sqlite", source=str(source), max_circuits=4, seed=seed))

    assert "Added 4 circuits" in out
    assert _input_counts(tmp_path / "b.sqlite") == _input_counts(tmp_path / "a.sqlite")


def test_cmd_select_circuits_says_when_it_stopped_early(tmp_path, capsys):
    source, dest = tmp_path / "big.sqlite", tmp_path / "q.sqlite"
    _make_and_tree_db(source, range(2, 22))

    cli.cmd_select_circuits(select_args(dest, source=str(source), max_circuits=3, seed=1))

    out = capsys.readouterr().out
    assert "20 circuits in" in out
    assert "3 of 3 examined in random order passed every netlist filter" in out
    assert "stopped at --max-circuits 3" in out
    assert "--seed 1 " in out


def test_cmd_select_circuits_warns_when_fewer_than_max_circuits_pass(tmp_path, capsys):
    source, dest = tmp_path / "big.sqlite", tmp_path / "q.sqlite"
    _make_and_tree_db(source, [2, 3, 4])

    cli.cmd_select_circuits(select_args(dest, source=str(source), max_circuits=10, seed=0))

    assert _input_counts(dest) == [2, 3, 4]
    assert "only 3 circuits passed the filters, fewer than --max-circuits 10" in capsys.readouterr().err
