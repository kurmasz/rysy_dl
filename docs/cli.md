# Rysy_dl Command Line Interface

## `generate-circuits`

This feature generates a database of combinational circuits.

### Edge limits: `--max-edges` and `--max-extra-edges`

An edge is a wire from an input or gate into a gate, including the output gate's inputs (NOT gates
are not counted). Every gate has at least two inputs, so a circuit with g gates has at least 2g
edges.

* `--max-edges N` leaves out circuits with more than N edges.
* `--max-extra-edges N` leaves out circuits with more than N edges beyond two per gate: 0 allows
  only 2-input gates, 1 allows one 3-input gate (or nothing wider), and so on. Because it is
  relative to the number of gates, one value suits every circuit size in a run.

Both can be given; a circuit must satisfy both. They are checked on each circuit's structure
before any gates are assigned, and `geng` is told the most edges a DAG can have and still pass, so
leaving circuits out this way costs almost nothing.

Why: almost all generation time goes to assigning gates and NOTs to graphs with many edges, and
very few of those circuits pass `--reject-redundant-inputs`. For 4 inputs and 4 gates, circuits
with at most 12 edges (`--max-extra-edges 4`) are 92% of what passes but about 7.5% of the work.
Passing circuits do not thin out steadily as edges increase, though (4 inputs and 4 gates: 928
with 13 edges, 576 with 14, 2,496 with 15), so a limit can leave out circuits a larger limit
would find.

### Parallel generation: `--workers N`

`--workers N` runs the expensive part of generation (every gate assignment, every NOT pattern, and
the circuit filters, for each circuit shape) in N processes. `--workers 0` uses one per CPU. nauty,
the structural filters (fan-in, fan-out, sources, edge limits), and all database writes stay in
the main process, which hands shapes to the workers a few at a time and collects their circuits in
order. So the database, the order of its rows, and the filter stats are the same for any number of
workers.

Expect a speed-up of roughly the number of performance cores. Notes:

* `--show-graphs` needs `--workers 1`, since it waits for a keypress after each circuit.
* Each DAG size starts its own pool of workers, which takes a second or two, so for small, quick
  runs (e.g. `--gate-assignment and-only`) more workers don't help.

## `generate-dbs`

`generate-dbs` builds databases from *recipes*: `generate-circuits` config files named after the
database they make, so `NAME.cfg` builds `@NAME.sqlite` (see [db.md](db.md#database-names)). The
recipes for the larger standard databases, which are too big to ship with `rysy_dl`, ship with it
instead, so anyone who has installed `rysy_dl` (and nauty) can build them:

```
rysy_dl generate-dbs circuit_templates_n3-9
```

* `--all` builds every standard database (not your own recipes, and not the databases that ship
  with `rysy_dl`).
* `--list` lists every recipe, what its database holds, and whether it has been built.
* `--show NAME` prints a recipe, e.g. to copy as a starting point for your own.
* Your own recipes go in your database folder (`RYSY_DL_DB_DIR`, default `~/.rysy_dl/db`), next to
  the databases they build: `~/.rysy_dl/db/gates5.cfg` makes `rysy_dl generate-dbs gates5` build
  `@gates5.sqlite`. They can't share a name with a standard recipe or start with `builtin_`, so a
  name means the same database on every machine.
* Give recipes short names, such as `gv1_3i5g`, and describe the database in the recipe's comments:
  the first comment line is what `--list` shows, and `generate-circuits` stores the whole recipe in
  the database it builds, where [`db-info`](#db-info) shows it.
* `--workers N` defaults to 0 (one process per CPU); the database is the same for any number.
  `--if-exists` and `--nauty-dir` work as for `generate-circuits`.
* All the names are checked before anything is built, so a typo can't stop a long run partway.

The recipes of the databases that ship with `rysy_dl` (`builtin_...`) are included for reference;
`generate-dbs` doesn't build those (in a source checkout, `scripts/generate_builtin_dbs.sh` does).

## `select-circuits`

`select-circuits` builds a new database holding the circuits in an existing database that pass a
set of filters. Its main use is making a small database for one PrairieLearn question: run the
filters once, offline, against a large database, and ship only the circuits that pass. The source
database is never modified. (To build a question's databases from a Python script instead, see
[questions.md](questions.md).)

```
rysy_dl select-circuits q3_and_or.sqlite --num-inputs 3 --num-gates-core 3-4 \
    --netlist-filter balanced_gate_mix --netlist-filter balanced_truth_table
```

* `--source DB` is the database to read. It defaults to the database packaged with `rysy_dl`;
  `@name.sqlite` names a database in `rysy_dl`'s own folder or your database folder (see
  [db.md](db.md#database-names)).
* The column options (`--num-inputs`, `--num-gates-core`, `--depth`, ...) are the same as
  `view-circuits`'s. Each takes `N` (an exact match) or `MIN-MAX` (an inclusive range). The
  database query checks them, so they cost almost nothing.
* `--netlist-filter NAME` runs the function `NAME` from `circuit_filters` on every circuit that
  passes the column options, and keeps the circuit only if it returns True. Give it more than once
  to require several filters. `--help` lists the names; `-` may be used in place of `_`.
* `--max-circuits N` adds at most `N` circuits, chosen at random from those that pass every
  filter (see below).
* `--seed S` makes the random choice repeatable: the same seed, source database, and filters
  always choose the same circuits. Without `--seed`, a seed is chosen for you and reported, so you
  can make the same database again later.
* If the output database already exists, you are asked whether to insert into it, overwrite it,
  or quit. `--if-exists insert` or `--if-exists overwrite` answers in advance, for scripts.
  `--max-circuits` counts only the circuits added by this run.

The circuits keep their order from the source database but get new ids. When it finishes,
`select-circuits` reports how many circuits passed the column options and how many of those
passed every netlist filter.

### Sampling: `--max-circuits` and `--seed`

A per-question database doesn't need every circuit that passes: a few thousand distinct circuits
is plenty for an "ask-me-another" question, and at about 100 bytes each, it keeps the database
small. With `--max-circuits N`, `select-circuits` puts the circuits that match the column options
in a random order and runs the netlist filters on them one at a time until `N` pass. The result is
a uniformly random sample of the circuits that pass every filter, and the netlist filters, which
are the slow part, run only until the sample is full.

Because it stops early, `select-circuits` doesn't know how many circuits pass in all. It reports
how many it examined instead, e.g.

```
Added 500 circuits to 'q3_and_or.sqlite'
  10989 circuits in '.../builtin_gv1_g2-4.sqlite' match the column filters
  500 of 3013 examined in random order passed every netlist filter (stopped at --max-circuits 500)
  seed: 1234 (run with --seed 1234 to choose the same circuits again)
```

so about one circuit in six passes, roughly 1,800 of the 10,989. If fewer than `N` circuits pass,
all of them are added and a warning says so.

From Python, `circuit_database.select_circuits` does the same thing, and its netlist filters can
be any function that takes a netlist, e.g. `functools.partial(balanced_truth_table,
min_rows_of_each_value=3)`:

```python
from rysy_dl import circuit_database, circuit_filters

counts = circuit_database.select_circuits(
    "@builtin_gv1_g2-4.sqlite", "q3_and_or.sqlite",
    [circuit_filters.balanced_gate_mix, circuit_filters.balanced_truth_table],
    max_circuits=500, seed=1234,
    num_inputs=3, num_gates_core=(3, 4),
)
print(counts.num_matched, counts.num_examined, counts.num_selected)
```

## `db-info`

`rysy_dl db-info DB ...` shows what each database holds (how many circuits, by number of inputs
and core gates) and how it was built. With no database, it shows the one packaged with `rysy_dl`.

Every database records how its circuits got there: one entry for each run of `generate-circuits`
(including `generate-dbs`), `select-circuits`, `select_circuits`, or `selected_circuits_db` that added
to it. `generate-circuits` keeps its settings and the whole text of its recipe or config file,
comments included, so the description travels with the database wherever it is copied. A
selection keeps its source database, filters, and counts, and also the source's own history, so a
question's database can show the recipe its circuits ultimately came from:

```
$ rysy_dl db-info question/g3.sqlite
.../question/g3.sqlite (20.0 KB): 20 circuits
    inputs  gates  circuits
         3      3        20

How it was built:
  1. selected_circuits_db, 2026-12-14 16:54, rysy_dl 0.1.0: added 20 circuits in 0.0s
     source: @small.sqlite
     column_filters: num_gates_core=3
     netlist_filters: balanced_gate_mix
     max_circuits: 20
     ...
     How @small.sqlite was built:
       1. generate-circuits, 2026-12-14 16:54, rysy_dl 0.1.0: added 681 circuits in 2.8s
          num_inputs: 3
          num_gates: 2-3
          ...
          recipe (small_3i3g.cfg):
            | # 3 inputs and 2-3 core gates, every gate assignment and NOT pattern.
            | num_inputs: 3
            ...
```

A run that stops partway (an error, Ctrl-C) is listed as "did not finish". Other databases are
named by `@` name or file name only, never by full path, so a database you share doesn't carry the
folders of the computer it was built on. Databases built before `rysy_dl` kept this history, which
includes the ones that ship with it until they are rebuilt, have none.

From Python, `CircuitDatabase.build_history()` returns the same history as a list of dicts.
