"""
circuit_database.py

Manage a database of combinatorial circuits that can be used for computer organization homework problems.

Schema:
  id: int, primary key
  num_gates_core: int (every gate except NOT gates; "core" gates)
  num_gates_total: int (every gate, including NOT gates)
  num_inputs: int
  depth: int
  max_indegree: int
  max_gate_outdegree: int
  max_input_outdegree: int
  gate_type_mask: integer bitmask
  max_shared_subcircuit_depth: int (0 if no gate output is shared; see graph_filters.max_shared_subcircuit_depth)
  graph: blob (see circuit_serialization.circuit_to_bytes)

The file's format version is stored in `PRAGMA user_version` (see `FORMAT_VERSION`); `upgrade`
converts files written in older formats.
"""

from collections import namedtuple
import os
import pickle   # only for reading graphs written in format version 0, in `upgrade`
import random
import sqlite3
from pathlib import Path
import sys
import warnings
from typing import Callable, ClassVar, Optional, TYPE_CHECKING

import networkx as nx

from . import graph_filters

from .graph_analyzers import num_sources_and_gates
from .circuit_serialization import bytes_to_circuit, circuit_to_bytes, serializable_to_circuit
from .db import (DEFAULT_DB_PATH, check_not_builtin, db_not_found_message, is_at_name, is_builtin_name,
                 resolve_db_path)
from .logging_config import get_logger

if TYPE_CHECKING:
    from .circuit import Circuit

logger = get_logger(__name__)

TABLE_NAME = 'circuits'

# The database format this code reads and writes, stored in the file's PRAGMA user_version:
#   0: graphs pickled as circuit_serialization.circuit_to_serializable dicts
#   1: graphs encoded with circuit_serialization.circuit_to_bytes
# `upgrade` converts older files.
FORMAT_VERSION = 1

# One bit per gate type that can appear in a circuit's 'gate' node attribute.
# 'src' (source/input nodes) is deliberately excluded -- it isn't a logic gate,
# so it shouldn't count toward gate_type_mask.
GATE_BITS = {
    'AND': 1 << 0,
    'OR': 1 << 1,
    'XOR': 1 << 2,
    'NAND': 1 << 3,
    'NOR': 1 << 4,
    'NOT': 1 << 5,
    'XNOR': 1 << 6,
}

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    num_gates_core      INTEGER NOT NULL,
    num_gates_total     INTEGER NOT NULL,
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

# Lets the usual question queries read only the matching rows instead of the whole table: for
# builtin_concrete_circuits_n4-8, a 3-input query reads 0.8 MB instead of 28 MB, for 5.6 MB more on disk.
# It speeds up queries but doesn't change what's stored, so it isn't part of FORMAT_VERSION;
# `upgrade` adds it to databases created without it.
INDEX_NAME = f"{TABLE_NAME}_by_size"
INDEX_SCHEMA = f"""
CREATE INDEX IF NOT EXISTS {INDEX_NAME}
    ON {TABLE_NAME} (num_inputs, num_gates_core, max_shared_subcircuit_depth)
"""

# Every column except id/graph, in schema order -- reused by CircuitDatabase.add (INSERT)
# and row_to_record (turning a row back into a dict).
_STAT_COLUMNS = ('num_gates_core', 'num_gates_total', 'num_inputs', 'depth', 'max_indegree',
                  'max_gate_outdegree', 'max_input_outdegree', 'gate_type_mask',
                  'max_shared_subcircuit_depth')


def gate_type_mask_of(graph):
    """
    Compute the `gate_type_mask` bitmask for `graph`: the bitwise OR of `GATE_BITS[gate]` for every
    distinct gate type (e.g. 'AND', 'NOT') found among the graph's node 'gate' attributes.

    :param graph: A networkx DiGraph representing a circuit, where every node has a 'gate' attribute.
    :returns: An int bitmask. Use ``gate_type_mask_of(graph) & GATE_BITS['NAND']`` to test for a specific gate.
    """
    mask = 0
    for node in graph.nodes():
        mask |= GATE_BITS.get(graph.nodes[node].get('gate'), 0)
    return mask


def circuit_stats(graph):
    """
    Compute every schema column (other than `id` and `graph`) for a circuit graph.

    :param graph: A networkx DiGraph representing a circuit, as produced by `circuit_generator`.
    :returns: A dict keyed by column name: num_gates_core, num_gates_total, num_inputs, depth,
              max_indegree, max_gate_outdegree, max_input_outdegree, gate_type_mask,
              max_shared_subcircuit_depth.
    """
    num_sources, num_gates_total, _ = num_sources_and_gates(graph)
    # Count NOTs by their assigned gate, not by shape: in a graph whose gates aren't assigned yet,
    # a node with one input and one output is not necessarily a NOT.
    num_not_gates = sum(1 for _, gate in graph.nodes(data='gate') if gate == 'NOT')

    gate_outdegrees = [graph.out_degree(n) for n in graph.nodes() if graph.in_degree(n) > 0]
    input_outdegrees = [graph.out_degree(n) for n in graph.nodes() if graph.in_degree(n) == 0]

    return {
        'num_gates_core': num_gates_total - num_not_gates,
        'num_gates_total': num_gates_total,
        'num_inputs': num_sources,
        'depth': nx.dag_longest_path_length(graph),
        'max_indegree': max((graph.in_degree(n) for n in graph.nodes()), default=0),
        'max_gate_outdegree': max(gate_outdegrees, default=0),
        'max_input_outdegree': max(input_outdegrees, default=0),
        'gate_type_mask': gate_type_mask_of(graph),
        'max_shared_subcircuit_depth': graph_filters.max_shared_subcircuit_depth(graph),
    }


def stat_filter_where(**filters):
    """
    Build a SQL WHERE clause that filters circuits on the schema's stat columns.

    Each keyword names a column in `_STAT_COLUMNS`. A single value requires an exact match, a
    ``(min, max)`` tuple requires a value in that inclusive range, and ``None`` skips filtering
    on that column.

    :returns: A ``(where, params)`` pair suitable for `CircuitDatabase.iterate`: `where` is the
              clause without the leading ``WHERE`` (or ``None`` if nothing is filtered), and
              `params` is the tuple of values for its ``?`` placeholders.
    :raises ValueError: If a keyword isn't a stat column.
    """
    where_parts = []
    params = []
    for column, value in filters.items():
        if column not in _STAT_COLUMNS:
            raise ValueError(f"Not a circuit stat column: {column!r}")
        if value is None:
            continue
        if isinstance(value, tuple):
            lo, hi = value
            where_parts.append(f"{column} BETWEEN ? AND ?")
            params.extend([lo, hi])
        else:
            where_parts.append(f"{column} = ?")
            params.append(value)
    return (" AND ".join(where_parts) or None), tuple(params)


def row_to_record(row):
    """
    Convert a `sqlite3.Row` (or any mapping with the schema's column names) into a plain dict.
    The `graph` column's encoded blob becomes a networkx DiGraph under the key 'netlist' (the
    column keeps its old name so existing database files don't need upgrading).

    :param row: A row from the `circuits` table, with column access by name (e.g. `row['graph']`).
    :returns: A dict with keys id, num_gates_core, num_gates_total, num_inputs, depth, max_indegree, max_gate_outdegree,
              max_input_outdegree, gate_type_mask, max_shared_subcircuit_depth, and netlist (a networkx DiGraph).
    """
    record = {col: row[col] for col in ('id',) + _STAT_COLUMNS}
    record['netlist'] = bytes_to_circuit(row['graph'])
    return record


def _create_schema(conn):
    """Create the circuits table and its index if the file doesn't have them yet, marking a new file with FORMAT_VERSION."""
    if not _schema_object_exists(conn, 'table', TABLE_NAME):
        conn.execute(SCHEMA)
        conn.execute(INDEX_SCHEMA)
        conn.execute(f"PRAGMA user_version = {FORMAT_VERSION}")
    conn.commit()


def _schema_object_exists(conn, kind, name):
    """True if the database has a table or index (`kind`) called `name`."""
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = ? AND name = ?", (kind, name)).fetchone() is not None


def _format_error(db_path, version):
    """The error for a database whose format version isn't FORMAT_VERSION."""
    if version < FORMAT_VERSION:
        return ValueError(f"{db_path} uses an older database format (version {version}). "
                          f"Convert it with: rysy_dl upgrade-db {db_path}")
    return ValueError(f"{db_path} uses database format version {version}, which is newer than this "
                      f"version of rysy_dl supports ({FORMAT_VERSION}). Upgrade rysy_dl to read it.")


class CircuitDatabase:
    """
    A connection to a circuit database that stays open across many `add`/`query`
    calls, instead of reconnecting for every single one.

    Reconnecting per call turns out to be cheap on its own (tens of microseconds) next to the cost
    of committing on every single insert (hundreds of microseconds, dominated by the fsync-like
    durability sync sqlite performs on every commit). So beyond just keeping the connection open,
    this class also batches commits: writes are committed every `commit_every` rows, and always on
    `close()` / context-manager exit. That trades a bit of crash-durability (you could lose up to
    `commit_every - 1` uncommitted rows if the process dies hard) for roughly two orders of
    magnitude less time spent on fsync during a big insertion run.

    Use as a context manager so the final commit and close happen even if an exception is raised
    partway through a batch of inserts::

        with CircuitDatabase(db_path) as db:
            for graph in circuits:
                db.add(graph)

    With no `db_path`, it opens the database packaged with rysy_dl, read-only::

        with CircuitDatabase() as db:
            circuit = db.get_random_circuit(num_inputs=3, num_gates_core=3)
    """

    # Factory used by `get_circuit` to turn a record into a `Circuit`. Left unset here so this
    # module has no dependency on `circuit.py`; the package `__init__.py` wires in `Circuit.from_entry`.
    default_circuit_factory: ClassVar[Optional[Callable[[dict], "Circuit"]]] = None

    def __init__(self, db_path=None, commit_every=500, circuit_factory=None, read_only=None):
        """
        Open the circuit database at `db_path`.

        :param db_path: Filesystem path where the sqlite database lives. Must already exist -- use
                         `create_database` to create a new database file. Defaults to
                         `rysy_dl.db.DEFAULT_DB_PATH`, the database packaged with rysy_dl. A string
                         prefixed with '@' (e.g. ``'@circuit_templates_n3-9.sqlite'``) names a database
                         in rysy_dl's own folder or the user's database folder (see
                         `rysy_dl.db.resolve_db_path`).
        :param commit_every: Commit after this many `add` calls since the last commit.
                              Larger values amortize the commit cost over more rows, at the cost of
                              losing more uncommitted work if the process crashes before the next commit.
        :param circuit_factory: Callable used by `get_circuit` to turn a record into a `Circuit`.
                                 Defaults to `default_circuit_factory` (set by the package `__init__.py`).
        :param read_only: Open the database read-only, so `add` raises instead of writing. Defaults to
                           True when `db_path` is omitted or is an '@builtin_' name (the databases
                           that ship with rysy_dl are only meant to be queried) and False otherwise.
        :raises FileNotFoundError: If `db_path` doesn't exist.
        :raises ValueError: If the database is in an older or newer format (see `upgrade`).
        """
        if read_only is None:
            read_only = db_path is None or is_builtin_name(db_path)
        if db_path is None:
            db_path = DEFAULT_DB_PATH
        given_path, db_path = db_path, resolve_db_path(db_path)
        if not os.path.exists(db_path):
            raise FileNotFoundError(db_not_found_message(given_path))
        self.db_path = db_path
        self.commit_every = commit_every
        self._circuit_factory = circuit_factory or type(self).default_circuit_factory
        self._pending = 0
        if read_only:
            self._conn = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)
        else:
            self._conn = sqlite3.connect(db_path)
            _create_schema(self._conn)
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version != FORMAT_VERSION:
            self._conn.close()
            self._conn = None
            raise _format_error(db_path, version)
        self._conn.row_factory = sqlite3.Row

    @property
    def closed(self):
        """True once `close` has been called."""
        return self._conn is None

    def _open_conn(self):
        """Return the sqlite connection, or raise a clear error if `close` has been called."""
        if self._conn is None:
            raise ValueError("CircuitDatabase is closed")
        return self._conn

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False

    def close(self):
        """Commit any pending inserts and close the connection. Safe to call more than once."""
        if self._conn is not None:
            try:
                self._conn.commit()
            finally:
                self._conn.close()
                self._conn = None

    def add(self, netlist):
        """
        Add a circuit, computing all schema columns from `netlist`.

        The netlist is stored in the `graph` blob column in the compact format of
        `circuit_serialization.circuit_to_bytes`; `row_to_record` reverses this when reading rows back.

        The insert is not necessarily committed immediately -- see the `commit_every` constructor
        argument. Call `commit()` directly if you need this row durable right away.

        :param netlist: A networkx DiGraph representing a circuit, as produced by `circuit_generator`.
        :returns: The `id` of the newly inserted row.
        """
        stats = circuit_stats(netlist)
        blob = circuit_to_bytes(netlist)

        columns = _STAT_COLUMNS + ('graph',)
        placeholders = ', '.join('?' for _ in columns)
        values = tuple(stats[col] for col in _STAT_COLUMNS) + (blob,)

        cursor = self._open_conn().execute(
            f"INSERT INTO {TABLE_NAME} ({', '.join(columns)}) VALUES ({placeholders})",
            values,
        )
        self._pending += 1
        if self._pending >= self.commit_every:
            self.commit()
        return cursor.lastrowid

    def commit(self):
        """Commit any inserts made since the last commit."""
        self._open_conn().commit()
        self._pending = 0

    def query(self, where=None, params=(), limit=None):
        """
        Query circuits from the database.

        :param where: Optional SQL boolean expression (without the leading ``WHERE``) using ``?``
                      placeholders for values, e.g. ``"num_gates_core <= ? AND gate_type_mask & ? != 0"``.
                      If omitted, every row is returned.
        :param params: Tuple of values to substitute for the ``?`` placeholders in `where`.
        :param limit: Optional maximum number of rows to return.
        :returns: A list of dicts (see `row_to_record`), one per matching circuit, ordered by `id`.
        """
        sql = f"SELECT * FROM {TABLE_NAME}"
        if where:
            sql += f" WHERE {where}"
        sql += " ORDER BY id"
        if limit is not None:
            sql += " LIMIT ?"
            params = tuple(params) + (limit,)

        rows = self._open_conn().execute(sql, params).fetchall()
        return [row_to_record(row) for row in rows]

    def iterate(self, where=None, params=()):
        """
        Iterate over circuits one row at a time, without loading the whole result set into memory.

        :param where: Optional SQL boolean expression (without the leading ``WHERE``) using ``?``
                      placeholders for values, e.g. ``"num_gates_core <= ?"``. If omitted, every row is
                      returned.
        :param params: Tuple of values to substitute for the ``?`` placeholders in `where`.
        :yields: A dict (see `row_to_record`) for each matching circuit, ordered by `id`.
        """
        sql = f"SELECT * FROM {TABLE_NAME}"
        if where:
            sql += f" WHERE {where}"
        sql += " ORDER BY id"

        cursor = self._open_conn().execute(sql, params)
        for row in cursor:
            yield row_to_record(row)

    def get_entry(self, circuit_id):
        """
        Look up a single circuit by its primary key.

        :param circuit_id: The `id` of the circuit to fetch.
        :returns: A dict (see `row_to_record`), or ``None`` if no circuit with that id exists.
        """
        results = self.query(where="id = ?", params=(circuit_id,), limit=1)
        return results[0] if results else None

    def _to_circuit(self, entry):
        """Apply `_circuit_factory` to `entry` (see `row_to_record`), or return ``None`` if there's no entry."""
        if self._circuit_factory is None:
            raise RuntimeError("no circuit_factory configured")
        return self._circuit_factory(entry) if entry is not None else None

    def get_circuit(self, circuit_id):
        """
        Look up a single circuit by its primary key, as a `Circuit` object.

        :param circuit_id: The `id` of the circuit to fetch.
        :returns: A `Circuit`, or ``None`` if no circuit with that id exists.
        :raises RuntimeError: If no `circuit_factory` was configured (see `__init__`).
        """
        return self._to_circuit(self.get_entry(circuit_id))

    def iterate_entries(self, *, num_gates_core=None, num_gates_total=None, num_inputs=None, depth=None,
                        max_indegree=None, max_gate_outdegree=None, max_input_outdegree=None,
                        gate_type_mask=None, max_shared_subcircuit_depth=None):
        """
        Iterate over the circuits that match the given filters, one row at a time, ordered by `id`.

        Takes the same filter keywords as `get_random_entry` (see `stat_filter_where`), except that
        every filter defaults to ``None``, so with no arguments every circuit is returned.

        :yields: A dict (see `row_to_record`) for each matching circuit.
        """
        where, params = stat_filter_where(
            num_gates_core=num_gates_core, num_gates_total=num_gates_total, num_inputs=num_inputs,
            depth=depth, max_indegree=max_indegree,
            max_gate_outdegree=max_gate_outdegree, max_input_outdegree=max_input_outdegree,
            gate_type_mask=gate_type_mask, max_shared_subcircuit_depth=max_shared_subcircuit_depth,
        )
        return self.iterate(where, params)

    def get_random_entry(self, *, num_gates_core=None, num_gates_total=None, num_inputs=(1, 4), depth=None,
                          max_indegree=None, max_gate_outdegree=None, max_input_outdegree=None,
                          gate_type_mask=None, max_shared_subcircuit_depth=None, allow_empty_result=False,
                          has_shared_subexpressions=None):
        """
        Fetch a single circuit chosen uniformly at random, optionally filtered.

        Each keyword corresponds to a column in `_STAT_COLUMNS`. Pass a single value to require
        an exact match, a ``(min, max)`` tuple for an inclusive range (e.g. ``gate_type_mask=(2, 10)``),
        or leave it at its default (``None``) to skip filtering on that column.

        :returns: A dict (see `row_to_record`), or ``None`` if no circuit matches.
        """
        
        ### QQQ TODO Deprecate has_shared_subexpressions in favor of max_shared_subcircuit_depth, which is more general.
        if max_shared_subcircuit_depth is not None and has_shared_subexpressions is not None:
            raise ValueError("max_shared_subcircuit_depth and has_shared_subexpressions are mutually exclusive")
        
        if max_shared_subcircuit_depth is None and has_shared_subexpressions is not None:
            # True means at least one shared gate output, i.e. any depth of 1 or more.
            max_shared_subcircuit_depth = 0 if not has_shared_subexpressions else (1, sys.maxsize)
        
        
        where, params = stat_filter_where(
            num_gates_core=num_gates_core, num_gates_total=num_gates_total, num_inputs=num_inputs,
            depth=depth, max_indegree=max_indegree,
            max_gate_outdegree=max_gate_outdegree, max_input_outdegree=max_input_outdegree,
            gate_type_mask=gate_type_mask, max_shared_subcircuit_depth=max_shared_subcircuit_depth,
        )

        sql = f"SELECT * FROM {TABLE_NAME}"
        if where:
            sql += f" WHERE {where}"
        sql += " ORDER BY RANDOM() LIMIT 1"

        row = self._open_conn().execute(sql, params).fetchone()
        if row is None and not allow_empty_result:
            raise ValueError('No entry satisfied all requirements: ', sql, params)
        
        return row_to_record(row) if row is not None else None

    def get_random_circuit(self, *args, **kwargs):
        """
        Fetch a single circuit chosen uniformly at random from the whole table, as a `Circuit` object.

        :returns: A `Circuit`, or ``None`` if the table is empty.
        :raises RuntimeError: If no `circuit_factory` was configured (see `__init__`).
        """
        return self._to_circuit(self.get_random_entry(*args, **kwargs))

    def get_random_circuit_until(self, netlist_filters, *, max_attempts=100, on_failure="raise", **db_filters):
        """
        Draw random entries (see `get_random_entry`) until one's netlist passes every filter in
        `netlist_filters`, and return it as a `Circuit` (see `get_random_circuit`).

        Use this for requirements the database's columns can't express, such as a balanced mix of
        gate types or a truth table with enough 0s and 1s. The keyword arguments that select on
        columns (`num_inputs`, `num_gates_core`, ...) are checked by the query itself, so prefer
        them where they apply: they never cost a redraw.

        :param netlist_filters: Functions that each take a netlist and return True if it is
                                acceptable, e.g. ``circuit_filters.balanced_gate_mix``. They see the
                                netlist as stored, before the `Circuit` is built, so its sources may
                                not be labeled yet (a truth table without `variable_order` doesn't
                                need labels). They must not change the netlist. When `on_failure` is
                                ``"best"``, list them in priority order, most important first.
        :param max_attempts: How many entries to draw before giving up.
        :param on_failure: What to do if none of the `max_attempts` entries passes every filter:
                           ``"raise"`` raises a RuntimeError; ``"best"`` returns the best circuit
                           drawn and issues a warning naming the filters it fails. Netlists are
                           compared on the filters in order: the one passing the first filter on
                           which they differ is better (ties go to the earlier draw).
        :param db_filters: Requirements the database query checks, such as `num_inputs` or
                           `num_gates_core`; passed on to `get_random_entry`.
        :returns: A `Circuit`, or ``None`` if no entry matches `db_filters` and they include
                  ``allow_empty_result=True``.
        :raises ValueError: If `max_attempts` is less than 1 or `on_failure` is not one of the above.
        :raises RuntimeError: If no netlist passes and `on_failure` is ``"raise"``.
        """
        if max_attempts < 1:
            raise ValueError(f"max_attempts must be at least 1, not {max_attempts!r}")
        if on_failure not in ("raise", "best"):
            raise ValueError(f"on_failure must be 'raise' or 'best', not {on_failure!r}")
        netlist_filters = tuple(netlist_filters)

        best, best_results = None, None
        for _ in range(max_attempts):
            entry = self.get_random_entry(**db_filters)
            if entry is None:
                return None
            netlist = entry['netlist']
            if on_failure == "raise":
                # Only whether it passes everything matters, so stop at the first failure.
                if all(f(netlist) for f in netlist_filters):
                    return self._to_circuit(entry)
                continue
            results = tuple(bool(f(netlist)) for f in netlist_filters)
            if all(results):
                return self._to_circuit(entry)
            # Tuples compare element by element, and True > False, so this keeps the entry
            # that passes the first filter on which the two differ.
            if best_results is None or results > best_results:
                best, best_results = entry, results

        if on_failure == "raise":
            raise RuntimeError(
                f"none of {max_attempts} netlists drawn passed every filter "
                f"(db filters: {db_filters})"
            )
        failed = [_filter_name(f) for f, passed in zip(netlist_filters, best_results) if not passed]
        warnings.warn(
            f"none of {max_attempts} netlists drawn passed every filter; returning one that fails "
            f"{', '.join(failed)} (db filters: {db_filters})",
            stacklevel=2,
        )
        return self._to_circuit(best)


def _filter_name(f):
    """A readable name for a filter function, for messages."""
    name = getattr(f, "__qualname__", None) or getattr(f, "__name__", None)
    return name if name else repr(f)

def create(db_path):
    """
    Create a new circuit database at `db_path`, or verify that an existing file at that path
    already has the required table. Safe to call every time (`CREATE TABLE IF NOT EXISTS`).

    This just ensures the schema exists and doesn't keep a connection open; if you're about to add
    or query circuits, use `CircuitDatabase` directly (ideally as a context manager) instead, so you
    don't pay a separate reconnect for every operation.

    :param db_path: Filesystem path where the sqlite database should live. A string prefixed with
                    '@' (e.g. ``'@circuit_templates_n3-9.sqlite'``) names a database instead (see
                    `rysy_dl.db.resolve_db_path`): a new one is created in the user's database
                    folder, which is created too if need be.
    :raises ValueError: If `db_path` is an '@builtin_' name, which only the databases that ship
                        with rysy_dl may have.
    """
    check_not_builtin(db_path)
    path = resolve_db_path(db_path)
    if is_at_name(db_path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        _create_schema(conn)
    finally:
        conn.close()


# What `select_circuits` returns. num_examined is less than num_matched only when max_circuits was
# reached before every circuit that matches the column filters had been run through the netlist filters.
SelectionCounts = namedtuple('SelectionCounts', ['num_matched', 'num_examined', 'num_selected'])


def select_circuits(source, dest, netlist_filters=(), *, max_circuits=None, seed=None, **column_filters):
    """
    Build a database holding the circuits in `source` that pass the given filters, e.g. a small
    per-question database to ship with a PrairieLearn question. `source` is not changed.

    Two kinds of filter can be combined; a circuit is copied only if it passes all of them:

    * `column_filters` select on the database's stat columns (`num_inputs`, `num_gates_core`,
      `depth`, ...), as in `CircuitDatabase.iterate_entries`: a single value for an exact match
      or a ``(min, max)`` tuple for an inclusive range. The query checks these, so they are cheap.
    * `netlist_filters` are functions that take a netlist and return True if it is acceptable,
      such as those in `circuit_filters`. They run on circuits the column filters let through,
      and must not change the netlist.

    With `max_circuits`, at most that many circuits are copied, chosen uniformly at random from
    the circuits that pass every filter: the circuits that match the column filters are put in a
    random order, and the first `max_circuits` of them that pass the netlist filters are copied.
    The netlist filters stop running once that many pass, so a small sample of a large selection
    is quick. The same `seed`, source, and filters always choose the same circuits.

    Circuits are added in `source`'s order (also when sampled), so `dest`'s ids are new but its
    order is the same.

    :param source: Path of the database to read. ``None`` means the database packaged with
                   rysy_dl; a string prefixed with '@' names a database (see
                   `rysy_dl.db.resolve_db_path`).
    :param dest: Path of the database to write. Created if it doesn't exist; if it does, the
                 selected circuits are added to the ones already there.
    :param netlist_filters: Functions that each take a netlist and return a bool.
    :param max_circuits: The most circuits to add to `dest`, or ``None`` for every one that passes.
    :param seed: Seed for the random choice when `max_circuits` is given. ``None`` uses a different
                 choice each time.
    :param column_filters: Requirements on the stat columns; see `stat_filter_where`.
    :returns: A `SelectionCounts`: how many circuits in `source` passed the column filters
              (num_matched), how many of those were run through the netlist filters
              (num_examined), and how many passed them and were added to `dest` (num_selected).
    :raises FileNotFoundError: If `source` doesn't exist.
    :raises ValueError: If `source` and `dest` are the same file, `dest` is an '@builtin_' name,
                        a keyword isn't a stat column, `max_circuits` is less than 1, or `seed`
                        is given without `max_circuits`.
    """
    if max_circuits is not None and max_circuits < 1:
        raise ValueError(f"max_circuits must be at least 1, not {max_circuits!r}")
    if seed is not None and max_circuits is None:
        raise ValueError("seed is only used with max_circuits")
    check_not_builtin(dest)
    source_path = resolve_db_path(DEFAULT_DB_PATH if source is None else source)
    dest_path = resolve_db_path(dest)
    if not os.path.exists(source_path):
        raise FileNotFoundError(db_not_found_message(DEFAULT_DB_PATH if source is None else source))
    if os.path.exists(dest_path) and os.path.samefile(source_path, dest_path):
        raise ValueError(f"source and dest are the same database: {dest_path}")
    # Check the column names before creating dest, so a typo doesn't leave an empty file behind.
    where, params = stat_filter_where(**column_filters)
    netlist_filters = tuple(netlist_filters)

    create(dest_path)
    with CircuitDatabase(source_path, read_only=True) as source_db, CircuitDatabase(dest_path) as dest_db:
        if max_circuits is None:
            # Stream: every matching circuit is examined, and added as soon as it passes.
            num_examined = num_selected = 0
            for entry in source_db.iterate(where, params):
                num_examined += 1
                if all(f(entry['netlist']) for f in netlist_filters):
                    dest_db.add(entry['netlist'])
                    num_selected += 1
            num_matched = num_examined
        else:
            # Shuffle just the ids (cheap even for a large selection), then load circuits in that
            # order until enough pass. Taking the first passing circuits of a uniformly random
            # order is a uniformly random sample of the passing circuits.
            sql = f"SELECT id FROM {TABLE_NAME}" + (f" WHERE {where}" if where else "") + " ORDER BY id"
            ids = [row[0] for row in source_db._open_conn().execute(sql, params)]
            random.Random(seed).shuffle(ids)
            num_matched, num_examined, chosen = len(ids), 0, []
            for circuit_id in ids:
                if len(chosen) == max_circuits:
                    break
                num_examined += 1
                entry = source_db.get_entry(circuit_id)
                if all(f(entry['netlist']) for f in netlist_filters):
                    chosen.append(entry)
            for entry in sorted(chosen, key=lambda e: e['id']):
                dest_db.add(entry['netlist'])
            num_selected = len(chosen)
    logger.info("selected %d of %d matching circuits (%d examined) from %s into %s",
                num_selected, num_matched, num_examined, source_path, dest_path)
    return SelectionCounts(num_matched, num_examined, num_selected)


def build_question_db(script_file, name, netlist_filters=(), *, max_circuits=None, min_circuits=None,
                      seed=0, source=None, **column_filters):
    """
    Build the circuit database `<name>.sqlite` for a PrairieLearn question, in the directory that
    holds `script_file`. Meant for a script kept next to the question's server.py, run once before
    committing the databases it writes, with one call per database:

        build_question_db(__file__, 'g3', [balanced_gate_mix], num_inputs=3, num_gates_core=3,
                          max_circuits=150, min_circuits=50)

    The circuits are chosen as in `select_circuits`, with the same `netlist_filters`,
    `max_circuits`, `source`, and `column_filters`, but each call builds the database from scratch:
    an existing `<name>.sqlite` is replaced, not added to. With `max_circuits`, `seed` defaults to
    0, so running the script again builds the same database.

    If the build fails, including when fewer than `min_circuits` circuits pass the filters, there
    is no `<name>.sqlite` afterward (an older one is removed too), so a question can't go on using
    a database that no longer matches its script. The one exception is a `name` that would replace
    `source`: that raises before anything is touched.

    Prints a one-line summary.

    :param script_file: Path of the calling script (pass ``__file__``); the database is written to
                        its directory. A directory may be given instead.
    :param name: The database's name: it is written to `<name>.sqlite` (a name that already ends in
                 '.sqlite' is used as is). A plain file name, without directories.
    :param netlist_filters: Functions that each take a netlist and return a bool; see `select_circuits`.
    :param max_circuits: The most circuits to put in the database, chosen at random from those that
                         pass every filter, or ``None`` for every one that passes.
    :param min_circuits: The fewest circuits the database may hold, or ``None`` for no minimum.
    :param seed: Seed for the random choice when `max_circuits` is given; ignored otherwise.
    :param source: The database to choose circuits from; ``None`` means the database packaged with
                   rysy_dl. See `select_circuits`.
    :param column_filters: Requirements on the stat columns, e.g. ``num_inputs=3`` or
                           ``depth=(2, 4)``; see `stat_filter_where`.
    :returns: The `SelectionCounts` from `select_circuits`.
    :raises ValueError: If `name` isn't a plain file name or would replace `source`, if
                        `min_circuits` is more than `max_circuits`, if fewer than `min_circuits`
                        circuits pass the filters, or for any reason `select_circuits` raises one.
    :raises FileNotFoundError: If `source` doesn't exist.
    """
    if not name or '/' in name or os.sep in name or (os.altsep and os.altsep in name):
        raise ValueError(f"name must be a plain file name, without directories, not {name!r}")
    directory = script_file if os.path.isdir(script_file) else os.path.dirname(os.path.abspath(script_file))
    file_name = name if name.endswith('.sqlite') else name + '.sqlite'
    dest_path = os.path.join(directory, file_name)
    source_path = resolve_db_path(DEFAULT_DB_PATH if source is None else source)
    if os.path.exists(dest_path) and os.path.exists(source_path) and os.path.samefile(source_path, dest_path):
        raise ValueError(f"{file_name} would replace the source database: {dest_path}")

    # Build into a separate file and move it into place only once it is complete, so a run that
    # stops partway (an error, Ctrl-C) never leaves a partial database under the real name.
    partial_path = dest_path + '.partial'
    _remove_if_exists(partial_path)
    try:
        if min_circuits is not None and max_circuits is not None and min_circuits > max_circuits:
            raise ValueError(f"min_circuits ({min_circuits}) is more than max_circuits ({max_circuits})")
        counts = select_circuits(source, partial_path, netlist_filters, max_circuits=max_circuits,
                                 seed=None if max_circuits is None else seed, **column_filters)
        if min_circuits is not None and counts.num_selected < min_circuits:
            raise ValueError(
                f"only {_circuits(counts.num_selected)} pass the filters for {file_name} "
                f"({counts.num_matched} match the column filters), fewer than min_circuits "
                f"({min_circuits}); {file_name} was not built")
        os.replace(partial_path, dest_path)
    except BaseException:
        _remove_if_exists(partial_path)
        _remove_if_exists(dest_path)
        raise

    if max_circuits is not None and counts.num_selected == max_circuits:
        detail = f"a random sample; {counts.num_matched} match the column filters"
    else:
        detail = "every one that passes the filters"
    print(f"Built {file_name}: {_circuits(counts.num_selected)} ({detail})")
    return counts


def _circuits(count):
    """'1 circuit', '2 circuits', ..."""
    return f"{count} circuit" + ("" if count == 1 else "s")


def _remove_if_exists(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def upgrade(db_path):
    """
    Bring an existing circuit database up to the current format (`FORMAT_VERSION`), in place.

    The changes so far:
      * The old `num_gates` column (which counted NOT gates) becomes `num_gates_total`, and a new
        `num_gates_core` column counts every gate except NOT gates, computed from each stored graph.
      * Graphs pickled as `circuit_to_serializable` dicts (format version 0) are re-encoded with
        `circuit_serialization.circuit_to_bytes` (version 1), about a fifth of the size.
      * The query index (`INDEX_NAME`) is added if it's missing.

    The upgrade runs in a single transaction, so a failure leaves the file unchanged, and it
    compacts the file afterwards. Upgrading a database that is already current does nothing.

    :param db_path: Path to the sqlite database. A string prefixed with '@' names a database (see
                    `rysy_dl.db.resolve_db_path`).
    :returns: A list of short descriptions of the changes made; empty if the database was already
              current.
    :raises FileNotFoundError: If `db_path` doesn't exist.
    :raises ValueError: If the file doesn't have a recognizable circuits table, or is in a format
                        newer than this code knows.
    :raises RuntimeError: If another program has the database open.
    """
    given_path, db_path = db_path, resolve_db_path(db_path)
    if not os.path.exists(db_path):
        raise FileNotFoundError(db_not_found_message(given_path))

    conn = sqlite3.connect(db_path, isolation_level=None)   # transactions managed explicitly below
    try:
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({TABLE_NAME})")}
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        has_old_gate_count = 'num_gates' in columns
        if not has_old_gate_count and not {'num_gates_core', 'num_gates_total'} <= columns:
            raise ValueError(f"{db_path} has no '{TABLE_NAME}' table to upgrade")
        if version > FORMAT_VERSION:
            raise _format_error(db_path, version)
        rewrite_rows = has_old_gate_count or version < FORMAT_VERSION
        add_index = not _schema_object_exists(conn, 'index', INDEX_NAME)
        if not rewrite_rows and not add_index:
            return []

        # Take exclusive access up front. Otherwise another program reading the file (such as an open
        # view-circuits window) makes every write wait out the busy timeout, so the upgrade crawls
        # instead of failing.
        try:
            conn.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as e:
            if 'locked' not in str(e):
                raise
            raise RuntimeError(f"{db_path} is in use by another program (for example, an open "
                               f"view-circuits window). Close it and try again.") from e
        changes = []
        try:
            if has_old_gate_count:
                conn.execute(f"ALTER TABLE {TABLE_NAME} RENAME COLUMN num_gates TO num_gates_total")
                conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN num_gates_core INTEGER NOT NULL DEFAULT 0")
                changes.append("split num_gates into num_gates_core and num_gates_total")
            if rewrite_rows:
                updates = []
                for circuit_id, blob in conn.execute(f"SELECT id, graph FROM {TABLE_NAME}"):
                    if version == 0:
                        graph = serializable_to_circuit(pickle.loads(blob))
                    else:
                        graph = bytes_to_circuit(blob)
                    num_not_gates = sum(1 for _, gate in graph.nodes(data='gate') if gate == 'NOT')
                    updates.append((num_not_gates, circuit_to_bytes(graph), circuit_id))
                conn.executemany(
                    f"UPDATE {TABLE_NAME} SET num_gates_core = num_gates_total - ?, graph = ? WHERE id = ?",
                    updates)
                if version < FORMAT_VERSION:
                    changes.append(f"re-encoded {len(updates)} graphs compactly")
                conn.execute(f"PRAGMA user_version = {FORMAT_VERSION}")
            if add_index:
                conn.execute(INDEX_SCHEMA)
                changes.append("added the query index")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        if rewrite_rows:
            # Rewriting every row leaves pages partly empty (filling in num_gates_core alone made
            # builtin_concrete_circuits_n4-8 about 12% larger, and shorter graph blobs leave even more gaps).
            # VACUUM repacks the file.
            conn.execute("VACUUM")
        return changes
    finally:
        conn.close()
