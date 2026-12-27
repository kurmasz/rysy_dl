"""
rysy_dl: generate, filter, and draw combinatorial circuits for practice problems.

Vocabulary (the README's "Terms" section says the same):

  graph    A directed acyclic graph (a networkx DiGraph) with no gates assigned: just the
           structure that underlies a circuit. graph_filters and graph_analyzers work on these.
  netlist  A networkx DiGraph whose nodes have gates assigned: each node's 'gate' attribute is
           'src' for an input or a gate type such as 'AND' or 'NOT'.
  circuit  A `Circuit` object, which wraps a netlist (`circuit.netlist`).

How the layers fit together:

  * Module-level functions take and return netlists (or graphs). This includes the circuit_*
    modules: "circuit" in a module's name says what it is about, not what its functions take.
    For example, circuit_filters.balanced_gate_mix(netlist).
  * The classes, `Circuit` and `CircuitDatabase`, are the object layer and deal in `Circuit`s.
    `Circuit` methods delegate to the module-level functions, passing `self.netlist`.
    `CircuitDatabase` has both levels: get_entry, get_random_entry, and iterate return records
    holding a netlist (key 'netlist'), while get_circuit, get_random_circuit, and
    get_random_circuit_until return `Circuit`s. (get_random_circuit_until's netlist_filters still
    take netlists, so the functions in circuit_filters can be passed to it directly.)

Some older code doesn't follow this vocabulary yet: many parameters named `graph` hold netlists,
and some functions say "circuit" where they handle netlists (e.g.
circuit_serialization.serializable_to_circuit).
"""

from .circuit import Circuit
from .circuit_database import CircuitDatabase, selected_circuits_db
from .circuit_layout import assign_source_labels
from .db import here

def _default_circuit_factory(entry):
    assign_source_labels(entry['netlist'])
    return Circuit.from_entry(entry)
CircuitDatabase.default_circuit_factory = _default_circuit_factory
