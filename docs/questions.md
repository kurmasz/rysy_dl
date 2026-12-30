# Circuit databases for questions

A PrairieLearn question can use its own small database of circuits instead of the large database
packaged with `rysy_dl`. The circuits are chosen once, ahead of time, using whatever filters the
question needs, and the database is committed with the question. `selected_circuits_db` builds such
a database.

## Building the databases

Put a script such as `build_dbs_for_question.py` next to the question's `server.py`. Use one `with`
block for each database, and one `add_selected` call for each group of circuits to put in it:

```python
from rysy_dl import here, selected_circuits_db
from rysy_dl.circuit_filters import balanced_gate_mix, balanced_truth_table

filters = [balanced_truth_table, balanced_gate_mix]

with selected_circuits_db(here('quiz.sqlite')) as db:
    db.add_selected(filters, num_inputs=3, num_gates_core=3, num_circuits=150)
    db.add_selected(filters, num_inputs=3, num_gates_core=4, num_circuits=150)
```

Run it once (`python build_dbs_for_question.py`), then commit the script and the `.sqlite` files it
writes. This one writes `quiz.sqlite`. `here` gives the path of a file in the same folder as the script,
so the database goes there no matter where you run the script from. You can also give
`selected_circuits_db` any other path, or a name such as `'@my_circuits.sqlite'` to put the database in
your own database folder (see [db.md](db.md#database-names)).

The arguments are `add_selected(netlist_filters, *, num_circuits, source, seed, **column_filters)`.
Everything after `netlist_filters` must be given by name.

* The filters say which circuits are acceptable (see below).
* `num_circuits` is how many circuits to add, chosen at random from those that pass every filter. If
  fewer pass, the build stops with an error that says how many do. Leave it out to add every circuit
  that passes.
* `source` is the database to take circuits from. The default is the one packaged with `rysy_dl`. It
  can be a path, or a database name such as `'@gv1_g2-5.sqlite'` (see
  [db.md](db.md#database-names)). If you will share the question, use a name rather than a path, so
  the script also works on other people's machines.
* `seed` changes the random choice. It is 0 unless you give another, so running the script again
  chooses the same circuits.

Use a separate call for each number of gates to control the mix. There are far more large circuits
than small ones, so a single selection with `num_gates_core=(3, 4)` would be nearly all 4-gate
circuits. Give each call different column filters: a circuit chosen by two calls is added twice.

An existing database is replaced only if the whole block succeeds. Otherwise, the old one is left as
it was.

The script prints a summary such as `Built quiz.sqlite: 300 circuits, 130 distinct truth tables`. If
there are few distinct truth tables, students will keep seeing the same answers.

The database records how it was built, including the source database's own history. To see it, run
`rysy_dl db-info quiz.sqlite` (see [cli.md](cli.md#db-info)).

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

Build one database for each variant, named after it, so that only the build script says what each
variant contains:

```python
with selected_circuits_db(here('practice.sqlite')) as db:
    ...

with selected_circuits_db(here('quiz.sqlite')) as db:
    ...
```

`server.py` then opens the variant's database by name:

```python
variant = data['preferences']['variant']
with CircuitDatabase(f'{variant}.sqlite', read_only=True) as db:
    ...
```

List the same names in the `enum` for the `variant` preference in the question's `info.json`.

## Using a database in `server.py`

PrairieLearn runs `server.py` with the question's folder as the current directory, so the file name is
enough:

```python
from rysy_dl import CircuitDatabase

def generate(data):
    with CircuitDatabase('quiz.sqlite', read_only=True) as db:
        # num_inputs=None: the database holds only this question's circuits, so turn off
        # get_random_circuit's default of 1-4 inputs.
        circuit = db.get_random_circuit(num_inputs=None)

    # Label the inputs x, y, z, ... from the top of the diagram down. Node order then need not match
    # label order, so tell the truth table the order of its columns.
    input_names = ['x', 'y', 'z', 'w'][:circuit.num_inputs]
    circuit.assign_source_labels(input_names, source_order='top_to_bottom')
    table = circuit.generate_truth_table(variable_order=input_names)
    ...
```

The `select-circuits` command ([cli.md](cli.md#select-circuits)) does the same selection from the
shell. It is handy for trying out filters, e.g. to see how many circuits pass them.

## Showing the circuit

`to_image_url()` returns a drawing of the circuit as a `data:` URL: a string that contains the whole
image. Save it in `generate()`, after labeling the inputs:

```python
    data['params']['circuit'] = circuit.to_image_url()
```

and use it as the `src` of an image in `question.html`:

```html
<img src="{{params.circuit}}" alt="Circuit diagram" class="img-fluid">
```

If the image must depend on the student's answer, or is large, use PrairieLearn's `file()` instead; see
[dynamic_images.md](dynamic_images.md).
