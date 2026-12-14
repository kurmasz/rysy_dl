"""
Unit tests for the filtering parts of circuit_database.py, and for upgrading old databases."""

import os
import pickle
import sqlite3
import sys

import networkx as nx
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from rysy_dl import circuit_database
from rysy_dl import Circuit
from rysy_dl.circuit_database import CircuitDatabase, stat_filter_where
from rysy_dl.circuit_filters import balanced_gate_mix
from rysy_dl.circuit_serialization import circuit_to_serializable


def _and_tree(num_inputs):
    """A circuit with `num_inputs` sources all feeding a single AND gate."""
    graph = nx.DiGraph()
    for source in range(num_inputs):
        graph.add_node(source, gate='src')
    graph.add_node(num_inputs, gate='AND')
    for source in range(num_inputs):
        graph.add_edge(source, num_inputs)
    return graph


@pytest.fixture
def db(tmp_path):
    """A database holding AND trees with 2, 3, 4, and 5 inputs (ids 1-4, in that order)."""
    db_path = str(tmp_path / "circuits.sqlite")
    circuit_database.create(db_path)
    with CircuitDatabase(db_path) as database:
        for num_inputs in (2, 3, 4, 5):
            database.add(_and_tree(num_inputs))
        database.commit()
        yield database


# ── test stat_filter_where ────────────────────────────────────────────────────────────────────

def test_stat_filter_where_no_filters():
    assert stat_filter_where() == (None, ())


def test_stat_filter_where_all_none_is_no_filter():
    assert stat_filter_where(num_gates_core=None, depth=None) == (None, ())


def test_stat_filter_where_exact_value():
    assert stat_filter_where(num_inputs=3) == ("num_inputs = ?", (3,))


def test_stat_filter_where_range():
    assert stat_filter_where(depth=(2, 4)) == ("depth BETWEEN ? AND ?", (2, 4))


def test_stat_filter_where_combines_with_and():
    where, params = stat_filter_where(num_gates_core=1, num_inputs=(2, 3))

    assert where == "num_gates_core = ? AND num_inputs BETWEEN ? AND ?"
    assert params == (1, 2, 3)


def test_stat_filter_where_rejects_unknown_column():
    with pytest.raises(ValueError):
        stat_filter_where(graph=1)


# ── test iterate_entries ────────────────────────────────────────────────────────────────────

def test_iterate_entries_no_filters_returns_everything_in_id_order(db):
    assert [entry['num_inputs'] for entry in db.iterate_entries()] == [2, 3, 4, 5]


def test_iterate_entries_exact_value(db):
    entries = list(db.iterate_entries(num_inputs=4))

    assert [entry['id'] for entry in entries] == [3]
    assert isinstance(entries[0]['netlist'], nx.DiGraph)


def test_iterate_entries_range_is_inclusive(db):
    assert [entry['num_inputs'] for entry in db.iterate_entries(num_inputs=(3, 4))] == [3, 4]


def test_iterate_entries_shared_subcircuit_depth_filter(db):
    # AND trees never share an internal node.
    assert list(db.iterate_entries(max_shared_subcircuit_depth=(1, 99))) == []
    assert len(list(db.iterate_entries(max_shared_subcircuit_depth=0))) == 4


def test_iterate_entries_no_match(db):
    assert list(db.iterate_entries(num_inputs=9)) == []


# ── test get_random_entry ────────────────────────────────────────────────────────────────────

def test_get_random_entry_applies_filters(db):
    for _ in range(10):
        assert db.get_random_entry(num_inputs=5)['id'] == 4


def test_get_random_entry_no_match_raises(db):
    with pytest.raises(ValueError):
        db.get_random_entry(num_inputs=9)


def test_get_random_entry_no_match_allowed(db):
    assert db.get_random_entry(num_inputs=9, allow_empty_result=True) is None


def test_get_random_entry_has_shared_subexpressions(db):
    # Inputs 0, 1 -> AND 2 -> AND 3, and 3 feeds both 4 and 5, which feed the output 6.
    shared = nx.DiGraph()
    shared.add_nodes_from([0, 1], gate='src')
    shared.add_nodes_from([2, 3, 4, 5, 6], gate='AND')
    shared.add_edges_from([(0, 2), (1, 2), (2, 3), (0, 3), (3, 4), (3, 5), (1, 4), (0, 5), (4, 6), (5, 6)])
    db.add(shared)
    db.commit()

    for _ in range(10):
        assert db.get_random_entry(has_shared_subexpressions=True)['id'] == 5
        assert db.get_random_entry(has_shared_subexpressions=False)['id'] != 5


def test_get_random_entry_rejects_both_shared_filters(db):
    with pytest.raises(ValueError):
        db.get_random_entry(has_shared_subexpressions=False, max_shared_subcircuit_depth=0)


# ── test circuit_stats ────────────────────────────────────────────────────────────────────

def test_circuit_stats_records_max_shared_subcircuit_depth():
    # Inputs 0, 1 -> AND 2 -> AND 3, and 3 feeds both 4 and 5, which feed the output 6.
    graph = nx.DiGraph()
    graph.add_nodes_from([0, 1], gate='src')
    graph.add_nodes_from([2, 3, 4, 5, 6], gate='AND')
    graph.add_edges_from([(0, 2), (1, 2), (2, 3), (0, 3), (3, 4), (3, 5), (1, 4), (0, 5), (4, 6), (5, 6)])

    assert circuit_database.circuit_stats(graph)['max_shared_subcircuit_depth'] == 2



def test_circuit_stats_shared_depth_ignores_inverted_inputs():
    # A' feeds both ANDs: an inverted input, not a shared term.
    graph = nx.DiGraph()
    graph.add_nodes_from([0, 1], gate='src')
    graph.add_node(2, gate='NOT')
    graph.add_nodes_from([3, 4], gate='AND')
    graph.add_node(5, gate='OR')
    graph.add_edges_from([(0, 2), (2, 3), (1, 3), (2, 4), (1, 4), (3, 5), (4, 5)])

    assert circuit_database.circuit_stats(graph)['max_shared_subcircuit_depth'] == 0

def _with_source_nots():
    """(A' * B) + (A * B'): inputs 0 and 1, NOTs 2 and 3, ANDs 4 and 5, output OR 6."""
    graph = nx.DiGraph()
    graph.add_nodes_from([0, 1], gate='src')
    graph.add_nodes_from([2, 3], gate='NOT')
    graph.add_nodes_from([4, 5], gate='AND')
    graph.add_node(6, gate='OR')
    graph.add_edges_from([(0, 2), (2, 4), (1, 4), (0, 5), (1, 3), (3, 5), (4, 6), (5, 6)])
    return graph


def test_circuit_stats_core_gates_exclude_nots():
    stats = circuit_database.circuit_stats(_with_source_nots())
    assert stats['num_gates_core'] == 3
    assert stats['num_gates_total'] == 5


def test_circuit_stats_counts_nots_by_gate_not_shape():
    # Gate 2 has one input and one output, like a NOT, but it is an AND.
    graph = nx.DiGraph()
    graph.add_nodes_from([0, 1], gate='src')
    graph.add_nodes_from([2, 3], gate='AND')
    graph.add_edges_from([(0, 2), (2, 3), (1, 3)])
    stats = circuit_database.circuit_stats(graph)
    assert stats['num_gates_core'] == stats['num_gates_total'] == 2


def test_get_random_entry_filters_on_core_and_total_gates(db):
    db.add(_with_source_nots())
    db.commit()
    # The AND trees (ids 1-4) each have one gate and no NOTs.
    assert db.get_random_entry(num_inputs=None, num_gates_core=3)['id'] == 5
    assert db.get_random_entry(num_inputs=None, num_gates_total=5)['id'] == 5
    assert db.get_random_entry(num_inputs=None, num_gates_total=3, allow_empty_result=True) is None


# ── test upgrade ────────────────────────────────────────────────────────────────────────────

# The schema before num_gates was split into num_gates_core and num_gates_total.
_OLD_SCHEMA = """
CREATE TABLE circuits (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    num_gates           INTEGER NOT NULL,
    num_inputs          INTEGER NOT NULL,
    depth               INTEGER NOT NULL,
    max_indegree        INTEGER NOT NULL,
    max_gate_outdegree  INTEGER NOT NULL,
    max_input_outdegree INTEGER NOT NULL,
    gate_type_mask      INTEGER NOT NULL,
    max_shared_subcircuit_depth INTEGER NOT NULL,
    graph               BLOB NOT NULL
)
"""


@pytest.fixture
def old_db_path(tmp_path):
    """An old-schema database holding an AND tree (id 1) and a circuit with two NOTs (id 2)."""
    path = str(tmp_path / "old.sqlite")
    conn = sqlite3.connect(path)
    conn.execute(_OLD_SCHEMA)
    for graph in (_and_tree(3), _with_source_nots()):
        stats = circuit_database.circuit_stats(graph)
        conn.execute(
            "INSERT INTO circuits (num_gates, num_inputs, depth, max_indegree, max_gate_outdegree, "
            "max_input_outdegree, gate_type_mask, max_shared_subcircuit_depth, graph) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (stats['num_gates_total'], stats['num_inputs'], stats['depth'], stats['max_indegree'],
             stats['max_gate_outdegree'], stats['max_input_outdegree'], stats['gate_type_mask'],
             stats['max_shared_subcircuit_depth'], pickle.dumps(circuit_to_serializable(graph))))
    conn.commit()
    conn.close()
    return path


def test_upgrade_splits_num_gates(old_db_path):
    assert circuit_database.upgrade(old_db_path) == [
        "split num_gates into num_gates_core and num_gates_total",
        "re-encoded 2 graphs compactly",
        "added the query index",
    ]

    with CircuitDatabase(old_db_path, read_only=True) as db:
        tree, with_nots = db.query()
    assert (tree['num_gates_core'], tree['num_gates_total']) == (1, 1)
    assert (with_nots['num_gates_core'], with_nots['num_gates_total']) == (3, 5)


def test_upgraded_database_matches_a_new_one(old_db_path, tmp_path):
    circuit_database.upgrade(old_db_path)
    new_path = str(tmp_path / "new.sqlite")
    circuit_database.create(new_path)
    with CircuitDatabase(new_path) as db:
        db.add(_and_tree(3))
        db.add(_with_source_nots())

    with CircuitDatabase(old_db_path, read_only=True) as old, CircuitDatabase(new_path, read_only=True) as new:
        strip = lambda records: [{k: v for k, v in r.items() if k != 'netlist'} for r in records]
        assert strip(old.query()) == strip(new.query())


def test_upgraded_database_accepts_new_circuits(old_db_path):
    circuit_database.upgrade(old_db_path)
    with CircuitDatabase(old_db_path) as db:
        db.add(_and_tree(2))
        assert db.get_random_entry(num_inputs=None, num_gates_core=1, num_gates_total=1)['id'] in (1, 3)


def test_upgrade_twice_does_nothing_the_second_time(old_db_path):
    circuit_database.upgrade(old_db_path)
    assert circuit_database.upgrade(old_db_path) == []


def test_upgrade_current_database_does_nothing(tmp_path):
    path = str(tmp_path / "new.sqlite")
    circuit_database.create(path)
    assert circuit_database.upgrade(path) == []


def test_upgrade_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        circuit_database.upgrade(str(tmp_path / "missing.sqlite"))


def test_upgrade_rejects_file_without_circuits_table(tmp_path):
    path = str(tmp_path / "other.sqlite")
    sqlite3.connect(path).close()
    with pytest.raises(ValueError):
        circuit_database.upgrade(path)


def test_upgrade_failure_leaves_database_unchanged(old_db_path, monkeypatch):
    def broken(_):
        raise RuntimeError("boom")
    monkeypatch.setattr(circuit_database, 'serializable_to_circuit', broken)

    with pytest.raises(RuntimeError):
        circuit_database.upgrade(old_db_path)

    conn = sqlite3.connect(old_db_path)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(circuits)")}
    conn.close()
    assert 'num_gates' in columns and 'num_gates_core' not in columns


def test_upgrade_while_another_program_reads_fails_fast_and_changes_nothing(old_db_path):
    reader = sqlite3.connect(old_db_path)
    reader.execute("BEGIN")
    reader.execute("SELECT * FROM circuits").fetchone()    # holds a read lock, like an open view-circuits
    try:
        with pytest.raises(RuntimeError, match="in use by another program"):
            circuit_database.upgrade(old_db_path)
    finally:
        reader.close()

    assert circuit_database.upgrade(old_db_path)            # works once the reader is gone


# ── format version ──────────────────────────────────────────────────────────────────────────

def _user_version(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def test_new_database_is_marked_with_current_format(tmp_path):
    path = str(tmp_path / "new.sqlite")
    circuit_database.create(path)
    assert _user_version(path) == circuit_database.FORMAT_VERSION


def test_opening_old_format_says_to_upgrade(old_db_path):
    for read_only in (True, False):
        with pytest.raises(ValueError, match="rysy_dl upgrade-db"):
            CircuitDatabase(old_db_path, read_only=read_only)


def test_opening_newer_format_says_to_upgrade_rysy_dl(tmp_path):
    path = str(tmp_path / "new.sqlite")
    circuit_database.create(path)
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {circuit_database.FORMAT_VERSION + 1}")
    conn.commit()
    conn.close()
    with pytest.raises(ValueError, match="newer"):
        CircuitDatabase(path, read_only=True)
    with pytest.raises(ValueError, match="newer"):
        circuit_database.upgrade(path)


def test_upgrade_marks_database_with_current_format(old_db_path):
    circuit_database.upgrade(old_db_path)
    assert _user_version(old_db_path) == circuit_database.FORMAT_VERSION


def test_upgrade_keeps_graphs_identical(old_db_path):
    before = [_and_tree(3), _with_source_nots()]
    circuit_database.upgrade(old_db_path)
    with CircuitDatabase(old_db_path, read_only=True) as db:
        after = [record['netlist'] for record in db.query()]
    for a, b in zip(after, before):
        assert list(a.nodes(data=True)) == list(b.nodes(data=True))
        assert list(a.edges()) == list(b.edges())


def test_upgrade_converts_graphs_when_gate_counts_are_already_split(old_db_path):
    # The state of databases upgraded before the compact encoding: new columns, pickled graphs.
    conn = sqlite3.connect(old_db_path)
    conn.execute("ALTER TABLE circuits RENAME COLUMN num_gates TO num_gates_total")
    conn.execute("ALTER TABLE circuits ADD COLUMN num_gates_core INTEGER NOT NULL DEFAULT 0")
    conn.execute("UPDATE circuits SET num_gates_core = num_gates_total - (id = 2) * 2")
    conn.commit()
    conn.close()

    assert circuit_database.upgrade(old_db_path) == ["re-encoded 2 graphs compactly", "added the query index"]
    with CircuitDatabase(old_db_path, read_only=True) as db:
        tree, with_nots = db.query()
    assert (tree['num_gates_core'], tree['num_gates_total']) == (1, 1)
    assert (with_nots['num_gates_core'], with_nots['num_gates_total']) == (3, 5)


def test_graphs_are_stored_compactly(tmp_path):
    path = str(tmp_path / "new.sqlite")
    circuit_database.create(path)
    with CircuitDatabase(path) as db:
        db.add(_with_source_nots())
    conn = sqlite3.connect(path)
    (blob,) = conn.execute("SELECT graph FROM circuits").fetchone()
    conn.close()
    assert blob == circuit_database.circuit_to_bytes(_with_source_nots())


# ── query index ─────────────────────────────────────────────────────────────────────────────

def _has_index(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?",
                            (circuit_database.INDEX_NAME,)).fetchone() is not None
    finally:
        conn.close()


def test_new_database_has_query_index(tmp_path):
    path = str(tmp_path / "new.sqlite")
    circuit_database.create(path)
    assert _has_index(path)


def test_typical_question_query_uses_index(tmp_path):
    path = str(tmp_path / "new.sqlite")
    circuit_database.create(path)
    conn = sqlite3.connect(path)
    plan = conn.execute(
        "EXPLAIN QUERY PLAN SELECT * FROM circuits WHERE num_inputs = 3 "
        "AND num_gates_core BETWEEN 3 AND 4 AND max_shared_subcircuit_depth = 0").fetchall()
    conn.close()
    assert circuit_database.INDEX_NAME in plan[0][-1]


def test_upgrade_adds_missing_index_to_current_database(tmp_path):
    path = str(tmp_path / "new.sqlite")
    circuit_database.create(path)
    with CircuitDatabase(path) as db:
        db.add(_with_source_nots())
    conn = sqlite3.connect(path)
    conn.execute(f"DROP INDEX {circuit_database.INDEX_NAME}")
    conn.commit()
    conn.close()

    assert circuit_database.upgrade(path) == ["added the query index"]
    assert _has_index(path)
    with CircuitDatabase(path, read_only=True) as db:
        assert db.get_random_entry(num_inputs=2, num_gates_core=3)['num_gates_total'] == 5


def test_database_without_index_still_opens(tmp_path):
    path = str(tmp_path / "new.sqlite")
    circuit_database.create(path)
    conn = sqlite3.connect(path)
    conn.execute(f"DROP INDEX {circuit_database.INDEX_NAME}")
    conn.commit()
    conn.close()
    with CircuitDatabase(path, read_only=True) as db:
        assert db.query() == []


# ── test get_random_circuit_until ─────────────────────────────────────────────────────────────


def _num_inputs(netlist):
    return sum(1 for node in netlist if netlist.in_degree(node) == 0)


def _draw_in_order(monkeypatch, db, items):
    """Make db.get_random_entry return entries whose netlists are `items`, in order, and make the
    circuit factory return the netlist itself, so a test sees which item was chosen. Returns the
    kwargs of each get_random_entry call."""
    calls = []
    items = iter(items)

    def fake(**kwargs):
        calls.append(kwargs)
        return {"netlist": next(items)}

    monkeypatch.setattr(db, "get_random_entry", fake)
    monkeypatch.setattr(db, "_circuit_factory", lambda entry: entry["netlist"])
    return calls


def test_get_random_circuit_until_returns_a_passing_circuit(db):
    for _ in range(20):
        circuit = db.get_random_circuit_until([lambda n: _num_inputs(n) >= 4], num_inputs=None)
        assert isinstance(circuit, Circuit)
        assert _num_inputs(circuit.netlist) >= 4


def test_get_random_circuit_until_passes_db_filters_on(db):
    circuit = db.get_random_circuit_until([], num_inputs=3)
    assert _num_inputs(circuit.netlist) == 3


def test_get_random_circuit_until_filters_see_netlists(db):
    seen = []
    db.get_random_circuit_until([lambda n: seen.append(n) or True], num_inputs=None)
    assert isinstance(seen[0], nx.DiGraph)


def test_get_random_circuit_until_accepts_circuit_filters_directly(db):
    # every AND tree in the fixture uses one gate type, so balanced_gate_mix rejects them all
    with pytest.raises(RuntimeError):
        db.get_random_circuit_until([balanced_gate_mix], num_inputs=None, max_attempts=5)


def test_get_random_circuit_until_stops_at_first_pass(monkeypatch, db):
    calls = _draw_in_order(monkeypatch, db, [1, 2, 3, 4])
    assert db.get_random_circuit_until([lambda c: c >= 3], num_gates_core=2) == 3
    assert calls == [{"num_gates_core": 2}] * 3


def test_get_random_circuit_until_raises_when_nothing_passes(monkeypatch, db):
    _draw_in_order(monkeypatch, db, [1, 2, 3])
    with pytest.raises(RuntimeError, match="none of 3"):
        db.get_random_circuit_until([lambda n: False], max_attempts=3)


def test_get_random_circuit_until_best_prefers_earlier_filters(monkeypatch, db):
    # Each draw is the tuple of results its filters give; the filters are in priority order.
    draws = [(False, True, True), (True, False, False), (True, False, True), (True, False, True)]
    _draw_in_order(monkeypatch, db, draws)
    filters = [lambda n: n[0], lambda n: n[1], lambda n: n[2]]
    with pytest.warns(UserWarning, match="returning one that fails"):
        best = db.get_random_circuit_until(filters, max_attempts=4, on_failure="best")
    # (True, False, True) beats (False, True, True) because of the first filter and
    # (True, False, False) because of the third; ties go to the earlier draw.
    assert best is draws[2]


def test_get_random_circuit_until_best_warning_names_failed_filters(monkeypatch, db):
    def wide_enough(netlist):
        return True

    def balanced(netlist):
        return False

    _draw_in_order(monkeypatch, db, ["a", "b"])
    with pytest.warns(UserWarning, match="fails .*balanced") as record:
        db.get_random_circuit_until([wide_enough, balanced], max_attempts=2, on_failure="best")
    assert "wide_enough" not in str(record[0].message)


def test_get_random_circuit_until_best_does_not_warn_when_one_passes(monkeypatch, db, recwarn):
    _draw_in_order(monkeypatch, db, [1, 5])
    assert db.get_random_circuit_until([lambda n: n > 2], on_failure="best") == 5
    assert not recwarn.list


def test_get_random_circuit_until_no_matching_rows(db):
    assert db.get_random_circuit_until([lambda n: True], num_inputs=9, allow_empty_result=True) is None
    with pytest.raises(ValueError):
        db.get_random_circuit_until([lambda n: True], num_inputs=9)


@pytest.mark.parametrize("kwargs", [{"max_attempts": 0}, {"on_failure": "last"}])
def test_get_random_circuit_until_rejects_bad_arguments(db, kwargs):
    with pytest.raises(ValueError):
        db.get_random_circuit_until([], **kwargs)


# ── test select_circuits ──────────────────────────────────────────────────────────────────────

def _num_inputs_in(db_path):
    """The num_inputs of every circuit in the database at `db_path`, in id order."""
    with CircuitDatabase(db_path, read_only=True) as database:
        return [entry['num_inputs'] for entry in database.iterate()]


@pytest.fixture
def source_path(db):
    """Path of the `db` fixture's file: AND trees with 2, 3, 4, and 5 inputs (ids 1-4)."""
    db.commit()
    return db.db_path


def test_select_circuits_applies_column_filters(source_path, tmp_path):
    dest = str(tmp_path / "selected.sqlite")

    assert circuit_database.select_circuits(source_path, dest, num_inputs=(3, 4)) == (2, 2, 2)

    assert _num_inputs_in(dest) == [3, 4]
    assert _num_inputs_in(source_path) == [2, 3, 4, 5]


def test_select_circuits_applies_netlist_filters_after_column_filters(source_path, tmp_path):
    dest = str(tmp_path / "selected.sqlite")
    seen = []

    def odd_inputs(netlist):
        num_inputs = sum(1 for _, gate in netlist.nodes(data='gate') if gate == 'src')
        seen.append(num_inputs)
        return num_inputs % 2 == 1

    result = circuit_database.select_circuits(source_path, dest, [odd_inputs], num_inputs=(3, 5))

    assert result == (3, 3, 2)
    assert seen == [3, 4, 5]   # only the circuits the column filters let through, in order
    assert _num_inputs_in(dest) == [3, 5]


def test_select_circuits_requires_every_netlist_filter(source_path, tmp_path):
    dest = str(tmp_path / "selected.sqlite")

    result = circuit_database.select_circuits(source_path, dest, [lambda n: True, lambda n: False])

    assert result == (4, 4, 0)
    assert _num_inputs_in(dest) == []


def test_select_circuits_copies_netlists_unchanged(source_path, tmp_path):
    dest = str(tmp_path / "selected.sqlite")
    circuit_database.select_circuits(source_path, dest)

    with CircuitDatabase(source_path, read_only=True) as src, CircuitDatabase(dest, read_only=True) as out:
        originals, copies = list(src.iterate()), list(out.iterate())
        assert len(copies) == len(originals)
        for original, copy in zip(originals, copies):
            assert dict(copy['netlist'].nodes(data='gate')) == dict(original['netlist'].nodes(data='gate'))
            assert set(copy['netlist'].edges()) == set(original['netlist'].edges())


def test_select_circuits_adds_to_an_existing_database(source_path, tmp_path):
    dest = str(tmp_path / "selected.sqlite")
    circuit_database.select_circuits(source_path, dest, num_inputs=2)
    circuit_database.select_circuits(source_path, dest, num_inputs=5)

    assert _num_inputs_in(dest) == [2, 5]


def test_select_circuits_rejects_same_file(source_path):
    with pytest.raises(ValueError, match="same database"):
        circuit_database.select_circuits(source_path, source_path, num_inputs=2)

    assert _num_inputs_in(source_path) == [2, 3, 4, 5]


def test_select_circuits_unknown_column_does_not_create_dest(source_path, tmp_path):
    dest = tmp_path / "selected.sqlite"

    with pytest.raises(ValueError, match="Not a circuit stat column"):
        circuit_database.select_circuits(source_path, str(dest), num_wires=3)

    assert not dest.exists()


def test_select_circuits_missing_source_raises(tmp_path):
    dest = tmp_path / "selected.sqlite"

    with pytest.raises(FileNotFoundError):
        circuit_database.select_circuits(str(tmp_path / "missing.sqlite"), str(dest))

    assert not dest.exists()


# ── test select_circuits with max_circuits ────────────────────────────────────────────────────

@pytest.fixture
def many_path(tmp_path):
    """Path of a database of 20 AND trees with 2, 3, ..., 21 inputs (in that order)."""
    path = str(tmp_path / "many.sqlite")
    circuit_database.create(path)
    with CircuitDatabase(path) as database:
        for num_inputs in range(2, 22):
            database.add(_and_tree(num_inputs))
    return path


def _sample(source, tmp_path, name, *args, **kwargs):
    """Run select_circuits into a new database `name`; return its counts and the dest's num_inputs."""
    dest = str(tmp_path / name)
    counts = circuit_database.select_circuits(source, dest, *args, **kwargs)
    return counts, _num_inputs_in(dest)


def test_select_circuits_max_circuits_adds_a_sample_in_source_order(many_path, tmp_path):
    counts, chosen = _sample(many_path, tmp_path, "s.sqlite", max_circuits=5, seed=1)

    assert counts == (20, 5, 5)
    assert len(chosen) == 5
    assert chosen == sorted(chosen)
    assert set(chosen) <= set(range(2, 22))


def test_select_circuits_same_seed_chooses_the_same_circuits(many_path, tmp_path):
    _, first = _sample(many_path, tmp_path, "a.sqlite", max_circuits=5, seed=7)
    _, again = _sample(many_path, tmp_path, "b.sqlite", max_circuits=5, seed=7)
    others = [_sample(many_path, tmp_path, f"c{seed}.sqlite", max_circuits=5, seed=seed)[1]
              for seed in range(8, 13)]

    assert again == first
    assert any(other != first for other in others)


def test_select_circuits_sample_can_include_every_circuit(many_path, tmp_path):
    seen = set()
    for seed in range(40):
        seen.update(_sample(many_path, tmp_path, f"s{seed}.sqlite", max_circuits=5, seed=seed)[1])

    assert seen == set(range(2, 22))


def test_select_circuits_max_circuits_stops_running_netlist_filters_once_enough_pass(many_path, tmp_path):
    calls = []

    def even_inputs(netlist):
        calls.append(netlist)
        return sum(1 for _, gate in netlist.nodes(data='gate') if gate == 'src') % 2 == 0

    counts, chosen = _sample(many_path, tmp_path, "s.sqlite", [even_inputs], max_circuits=3, seed=3)

    assert chosen == sorted(chosen) and len(chosen) == 3
    assert all(n % 2 == 0 for n in chosen)
    assert counts.num_matched == 20
    assert counts.num_examined == len(calls) < 20
    assert counts.num_selected == 3


def test_select_circuits_max_circuits_larger_than_what_passes_adds_everything(many_path, tmp_path):
    counts, chosen = _sample(many_path, tmp_path, "s.sqlite", max_circuits=50, seed=0, num_inputs=(2, 6))

    assert counts == (5, 5, 5)
    assert chosen == [2, 3, 4, 5, 6]


@pytest.mark.parametrize("kwargs, message", [
    ({"max_circuits": 0}, "at least 1"),
    ({"seed": 3}, "only used with max_circuits"),
])
def test_select_circuits_rejects_bad_sampling_arguments(many_path, tmp_path, kwargs, message):
    dest = tmp_path / "s.sqlite"

    with pytest.raises(ValueError, match=message):
        circuit_database.select_circuits(many_path, str(dest), **kwargs)

    assert not dest.exists()


# ── test build_question_db ────────────────────────────────────────────────────────────────────

@pytest.fixture
def question_dir(tmp_path):
    """An empty directory standing in for a PrairieLearn question's directory."""
    path = tmp_path / "question"
    path.mkdir()
    return path


def _even_inputs(netlist):
    return sum(1 for _, gate in netlist.nodes(data='gate') if gate == 'src') % 2 == 0


def test_build_question_db_writes_named_database_next_to_script(source_path, question_dir):
    script = str(question_dir / "build_circuits.py")

    counts = circuit_database.build_question_db(script, 'g3', source=source_path, num_inputs=(3, 4))

    assert counts == (2, 2, 2)
    assert os.listdir(question_dir) == ["g3.sqlite"]
    assert _num_inputs_in(str(question_dir / "g3.sqlite")) == [3, 4]


def test_build_question_db_accepts_a_directory_and_a_name_ending_in_sqlite(source_path, question_dir):
    circuit_database.build_question_db(str(question_dir), 'g5.sqlite', source=source_path, num_inputs=5)

    assert os.listdir(question_dir) == ["g5.sqlite"]
    assert _num_inputs_in(str(question_dir / "g5.sqlite")) == [5]


def test_build_question_db_applies_netlist_filters(many_path, question_dir):
    circuit_database.build_question_db(str(question_dir), 'even', [_even_inputs], source=many_path,
                                       num_inputs=(2, 9))

    assert _num_inputs_in(str(question_dir / "even.sqlite")) == [2, 4, 6, 8]


def test_build_question_db_replaces_an_existing_database(source_path, question_dir):
    dest = str(question_dir / "g.sqlite")
    circuit_database.build_question_db(str(question_dir), 'g', source=source_path, num_inputs=(2, 3))
    circuit_database.build_question_db(str(question_dir), 'g', source=source_path, num_inputs=(2, 3))
    assert _num_inputs_in(dest) == [2, 3]

    circuit_database.build_question_db(str(question_dir), 'g', source=source_path, num_inputs=5)
    assert _num_inputs_in(dest) == [5]


def test_build_question_db_rebuilds_the_same_sample_by_default(many_path, question_dir):
    dest = str(question_dir / "s.sqlite")
    circuit_database.build_question_db(str(question_dir), 's', source=many_path, max_circuits=5)
    first = _num_inputs_in(dest)
    circuit_database.build_question_db(str(question_dir), 's', source=many_path, max_circuits=5)

    assert len(first) == 5
    assert _num_inputs_in(dest) == first


def test_build_question_db_seed_chooses_a_different_sample(many_path, question_dir):
    def sample(seed):
        circuit_database.build_question_db(str(question_dir), 's', source=many_path, max_circuits=5, seed=seed)
        return _num_inputs_in(str(question_dir / "s.sqlite"))

    default = sample(0)

    assert any(sample(seed) != default for seed in range(1, 6))


def test_build_question_db_min_circuits_met(source_path, question_dir):
    counts = circuit_database.build_question_db(str(question_dir), 'g', source=source_path,
                                                num_inputs=(2, 4), min_circuits=3)

    assert counts.num_selected == 3
    assert (question_dir / "g.sqlite").exists()


def test_build_question_db_too_few_circuits_leaves_no_database(source_path, question_dir):
    circuit_database.build_question_db(str(question_dir), 'g', source=source_path)   # an older build

    with pytest.raises(ValueError, match=r"only 2 circuits pass .* min_circuits \(3\)"):
        circuit_database.build_question_db(str(question_dir), 'g', source=source_path,
                                           num_inputs=(2, 3), min_circuits=3)

    assert os.listdir(question_dir) == []


def test_build_question_db_too_few_with_max_circuits_leaves_no_database(many_path, question_dir):
    with pytest.raises(ValueError, match="min_circuits"):
        circuit_database.build_question_db(str(question_dir), 's', [_even_inputs], source=many_path,
                                           max_circuits=10, min_circuits=5, num_inputs=(2, 7))

    assert os.listdir(question_dir) == []


def test_build_question_db_failed_build_removes_older_database(source_path, question_dir):
    circuit_database.build_question_db(str(question_dir), 'g', source=source_path)

    with pytest.raises(ValueError, match="num_wires"):
        circuit_database.build_question_db(str(question_dir), 'g', source=source_path, num_wires=3)

    assert os.listdir(question_dir) == []


def test_build_question_db_interrupted_build_leaves_no_partial_database(source_path, question_dir):
    def interrupt(netlist):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        circuit_database.build_question_db(str(question_dir), 'g', [interrupt], source=source_path)

    assert os.listdir(question_dir) == []


def test_build_question_db_rejects_min_circuits_above_max_circuits(many_path, question_dir):
    with pytest.raises(ValueError, match="more than max_circuits"):
        circuit_database.build_question_db(str(question_dir), 's', source=many_path,
                                           max_circuits=5, min_circuits=6)

    assert os.listdir(question_dir) == []


@pytest.mark.parametrize("name", ["", "sub/g3", os.path.join("sub", "g3")])
def test_build_question_db_rejects_names_with_directories(source_path, question_dir, name):
    with pytest.raises(ValueError, match="plain file name"):
        circuit_database.build_question_db(str(question_dir), name, source=source_path)

    assert os.listdir(question_dir) == []


def test_build_question_db_never_replaces_its_source(source_path):
    # source_path is circuits.sqlite in tmp_path, so 'circuits' in that directory names it.
    with pytest.raises(ValueError, match="would replace the source"):
        circuit_database.build_question_db(os.path.dirname(source_path), 'circuits', source=source_path)

    assert _num_inputs_in(source_path) == [2, 3, 4, 5]


def test_build_question_db_prints_a_summary(source_path, many_path, question_dir, capsys):
    circuit_database.build_question_db(str(question_dir), 'one', source=source_path, num_inputs=2)
    circuit_database.build_question_db(str(question_dir), 'sample', source=many_path, max_circuits=4)

    assert capsys.readouterr().out.splitlines() == [
        "Built one.sqlite: 1 circuit (every one that passes the filters)",
        "Built sample.sqlite: 4 circuits (a random sample; 20 match the column filters)",
    ]


def test_build_question_db_is_exported_from_the_package():
    import rysy_dl

    assert rysy_dl.build_question_db is circuit_database.build_question_db
