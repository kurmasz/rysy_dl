# Databases

`scripts/generate_builtin_dbs.sh` and `rysy_dl generate-dbs` generate several databases, each from a recipe in
`src/rysy_dl/db/recipes`. These databases are excluded from the git repo 
because of their size, with the exception of the default DB `builtin_concrete_circuits_n4-8.sqlite` and the sample DB `builtin_circuit_templates_n3-8.sqlite`

`builtin_concrete_circuits_n4-8.sqlite` contains all reasonable circuits whose number 


Databases with names of the form `db_name_nX-Y` 
Names end in `_nA-B`: the database holds circuits of A to B nodes, where a circuit's nodes are its inputs plus its
core gates (not NOT gates). A is the smallest `--num-inputs` plus the smallest `--num-gates` passed to
`generate-circuits`, and B is its `--max-nodes`. (A size in that range can still be empty if no circuit of that
size passes the filters.)


`builtin_concrete_circuits_n4-8.sqlite` (4.4MB): This is `rysy_dl`'s default database (the one used unless you specify something different).
 It contains concrete (fully specified) circuits of 4 to 8 nodes (2-4 inputs, 2-4 core gates): every gate
 assignment and every reduced NOT pattern for each DAG, so a question can use a circuit exactly as stored, with no
 gates or NOTs assigned afterward. It is generated with `--output-connections any` (the output gate may read
 internal gates, not just the sinks) and `--reject-redundant-inputs` (no gate input can be removed without
 changing the output). See `notes.txt` for how its variety compares with the earlier sinks-only database.
 Its recipe also sets `max_extra_edges: 7`, which leaves nothing out (no passing circuit has more
 than 7 edges beyond two per gate) but cuts about 40% of the build time.


`builtin_circuit_templates_n3-8.sqlite` (2.1MB): Circuit templates. It contains one example circuit for each DAG shape with 3 to 8 nodes (2-7 inputs, 1-6 core gates). These example circuits contain only `AND` gates.
 A typical workflow is for a PrairieLearn question's `server.py` to do the following:
    * Choose one example graph at random from the database (possibly with constraints)
    * Randomly assign gates to nodes
    * Randomly assign NOT gates to edges connected to sources.


`circuit_templates_n3-9.sqlite` (144MB): Similar to `builtin_circuit_templates_n3-8.sqlite` except it also contains 9-node circuits.


## Gate counts

Each circuit stores two gate counts:

* `num_gates_core`: every gate except NOT gates. This is what `generate-circuits --num-gates` counts.
* `num_gates_total`: every gate, including NOT gates.

The number of NOT gates is `num_gates_total - num_gates_core`. Both counts can be used as filters,
e.g. `get_random_circuit(num_inputs=3, num_gates_core=(3, 4))` or `view-circuits --num-gates-total 5`.


## Building the larger databases

The databases that are too big to ship with `rysy_dl` (such as `circuit_templates_n3-9.sqlite`) can
be built locally with `rysy_dl generate-dbs NAME`, from recipes that ship with `rysy_dl`. Your own
databases can be defined the same way, with recipes in your database folder. See
[cli.md](cli.md#generate-dbs).

## Database names

A database given as `@name.sqlite` (e.g. `@circuit_templates_n3-9.sqlite`) is named rather than
given by path, so code and scripts that use it, such as a shared question's `build_circuits.py`,
work on any machine.

**Names starting with `builtin_` are reserved** for the databases that ship with `rysy_dl`
(`@builtin_concrete_circuits_n4-8.sqlite` and `@builtin_circuit_templates_n3-8.sqlite`). Don't
give your own databases such names: creating or writing to an `@builtin_` database is an error, and
opening one is read-only by default. This guarantees that none of your databases is ever hidden by
one that ships with `rysy_dl`, now or in a later release.

`rysy_dl` looks for an `@` database in two folders, in this order:

1. `rysy_dl`'s own `db` folder (`src/rysy_dl/db` in a source checkout). `@builtin_` names are
   looked for only here.
2. Your database folder: the folder named by the `RYSY_DL_DB_DIR` environment variable, or
   `~/.rysy_dl/db` if it isn't set.

A new database created with an `@` name, e.g. `rysy_dl generate-circuits @my_circuits.sqlite`, goes
in your database folder, which is created if need be. If an `@` database can't be found, the error
lists both folders. (An old name for a shipped database, such as `@concrete_circuits_n4-8.sqlite`,
gets an error that suggests the new `builtin_` name.)

To keep your databases somewhere else, set the variable, e.g. in your shell's startup file:

```
export RYSY_DL_DB_DIR=/path/to/circuit_dbs
```
