# Circuit databases for questions

A PrairieLearn question can use its own small database of circuits instead of the large database
packaged with `rysy_dl`. The circuits are chosen once, ahead of time, using whatever filters the
question needs, and the database is committed with the question. `build_question_db` builds such a
database.

## Building the databases

Put a script such as `build_circuits.py` next to the question's `server.py`, with one call to
`build_question_db` for each database the question uses:

```python
from rysy_dl import build_question_db
from rysy_dl.circuit_filters import balanced_gate_mix, balanced_truth_table

filters = [lambda n: balanced_truth_table(n, min_rows_of_each_value=3), balanced_gate_mix]

build_question_db(__file__, 'g3', filters, num_inputs=3, num_gates_core=3, depth=(2, 4),
                  max_circuits=150, min_circuits=50)
build_question_db(__file__, 'g4', filters, num_inputs=3, num_gates_core=4, depth=(2, 4),
                  max_circuits=150, min_circuits=50)
```

Run it once (`python build_circuits.py`), then commit the `.sqlite` files it writes along with the
script, which records how they were made. Each call:

* writes `<name>.sqlite` (here `g3.sqlite` and `g4.sqlite`) in the script's directory, replacing
  any older copy;
* takes circuits from the database packaged with `rysy_dl`, or from `source=`: a path, or a
  database name such as `'@circuit_templates_n3-9.sqlite'` (see [db.md](db.md#database-names)).
  If you will share the question, use a name rather than a path, so the script also works on
  other people's machines;
* keeps only the circuits whose stats match the column filters and that pass every netlist filter
  (see below);
* with `max_circuits`, keeps at most that many, chosen at random. The random choice uses
  `seed=0` unless you pass another seed, so running the script again builds the same databases;
* with `min_circuits`, stops with an error if fewer than that many circuits pass. When a build
  fails, for this or any other reason, no `<name>.sqlite` is left (an older one is removed too),
  so the question can't keep using a database its script no longer describes;
* prints one line saying how many circuits it kept.

The arguments are `build_question_db(script_file, name, netlist_filters, *, max_circuits,
min_circuits, seed, source, **column_filters)`. Everything after `netlist_filters` must be given
by name.

### Column filters

Column filters select on the stats stored with each circuit: `num_inputs`, `num_gates_core`,
`num_gates_total`, `depth`, `max_indegree`, `max_gate_outdegree`, `max_input_outdegree`,
`gate_type_mask`, and `max_shared_subcircuit_depth`. A number requires an exact match, and a
`(min, max)` pair an inclusive range. The database query checks these, so they cost almost
nothing. (See [db.md](db.md#gate-counts) for the difference between `num_gates_core` and
`num_gates_total`.)

### Netlist filters

A netlist filter is any function that takes a netlist and returns `True` to keep the circuit. The
functions in `rysy_dl.circuit_filters` can be listed directly. Use a lambda to give one of them
different settings or to combine them:

```python
from rysy_dl.circuit_filters import balanced_gate_mix, balanced_truth_table, no_absorption

filters = [
    lambda n: balanced_truth_table(n, min_rows_of_each_value=3),
    lambda n: balanced_gate_mix(n) or no_absorption(n),
]
```

A circuit is kept only if it passes every function in the list. Netlist filters run only on the
circuits the column filters let through, so narrow the selection with column filters first.

## Questions with several variants

Build one database for each set of circuits a variant draws from, e.g. `g3` and `g4` above for
variants with three and four gates. `server.py` chooses a variant, then opens that variant's
database.

## Using a database in `server.py`

```python
import os
from rysy_dl import CircuitDatabase

QUESTION_DIR = os.path.dirname(os.path.abspath(__file__))

def generate(data):
    with CircuitDatabase(os.path.join(QUESTION_DIR, 'g3.sqlite'), read_only=True) as db:
        # num_inputs=None: the database holds only this question's circuits, so turn off
        # get_random_circuit's default of 1-4 inputs.
        circuit = db.get_random_circuit(num_inputs=None)
    ...
```

The `select-circuits` command ([cli.md](cli.md#select-circuits)) does the same selection from the
shell. It is handy for trying out filters, e.g. to see how many circuits pass them.
