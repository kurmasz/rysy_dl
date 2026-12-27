# Building circuit databases with `generate-dbs`

`rysy_dl` ships with a default 5MB database containing `xxx` circuits with 2-4 inputs and 2-4 gates (not counting NOT gates). The purpose of this database is to allow prospective users to quickly and easily experiment with the library.

Generating more challenging exercises requires a larger (tens to hundreds of megabyte), local database of circuits. Because these databases are too large to be reasonably included with the pypi package, they must be built locally. For simplicity, so `rysy_dl` includes several useful database *recipes*. Alternatively, you can use `generate-circuits` and provide your own custom configuration.

## Quick start

1. Install `rysy_dl` and `nauty` as explained in `README.md`.


2. List the available recipes:

   ```bash
   rysy_dl generate-dbs --list
   ```

4. Build a database by name:

   ```bash
   rysy_dl generate-dbs gv1_3i5g
   ```

5. Check what was built:

   ```bash
   rysy_dl db-info @gv1_3i5g.sqlite
   ```

6. Use the database by name, from any directory:

   ```python
   from rysy_dl import CircuitDatabase

   with CircuitDatabase('@gv1_3i5g.sqlite') as db:
       circuit = db.get_random_circuit(num_inputs=3, num_gates_core=5)
       print(circuit.to_expression(format='ascii'))
   ```

## Standard recipes

| Recipe | Contents | Circuits | Size | Build time |
|---|---|---|---|---|
| `circuit_templates_n3-9` | One AND-only example of each circuit shape with 3 to 9 nodes (inputs plus gates) | 581,370 | 51 MB | not recorded |
| `gv1_g2-5` | 2-4 inputs, 2-5 gates, at most 13 edges | over 1.8 million | about 150 MB | over 1 hour 40 minutes (estimate) |
| `gv1_3i5g` | 3 inputs, 5 gates, at most 13 edges | 237,234 | 18 MB | about 30 minutes |
| `gv1_4i5g` | 4 inputs, 5 gates, at most 13 edges | 1,570,741 | 127 MB | about 1.1 hours |

`gv1_g2-5` includes everything in `gv1_3i5g` and `gv1_4i5g`. Build one of those instead if you need only
that size.

Build times are for an 18-core Apple M5 Pro using every core. Expect longer times on a computer with
fewer or slower cores.

The list also shows recipes whose names start with `builtin_`. Those databases ship with `rysy_dl`,
ready to use, so `generate-dbs` does not build them.

## Where databases go

A recipe called `NAME` builds `NAME.sqlite` in `~/.rysy_dl/db`. To use a different directory, set the
`RYSY_DL_DB_DIR` environment variable. Refer to the database as `@NAME.sqlite`, and `rysy_dl` will find
it in that directory. See [db.md](db.md#database-names) for details.

## Writing your own recipe

Start from a copy of a standard recipe. Put it in the directory where your databases go, under a new
name:

```bash
mkdir -p ~/.rysy_dl/db
rysy_dl generate-dbs --show gv1_4i5g > ~/.rysy_dl/db/my_circuits.cfg
```

Edit `my_circuits.cfg`, then build it:

```bash
rysy_dl generate-dbs my_circuits
```

* Each setting is a line of the form `key: value`. The keys are the long options of
  `generate-circuits` with underscores instead of hyphens, so `--max-edges 13` becomes
  `max_edges: 13`. Run `rysy_dl generate-circuits --help` to see them all.
* Lines that start with `#` are comments. `--list` shows the first one as the recipe's description, so
  update it to match your changes.
* A recipe can't have the same name as a standard recipe, or a name that starts with `builtin_`.

Build time grows quickly with the number of inputs, gates, and edges. For example, raising
`max_edges` from 13 to 14 in `gv1_4i5g` increases the build time from about 1.1 hours to about 4 hours
and adds about 12% more circuits.

## Options

| Option | Effect |
|---|---|
| `--list` | List the recipes and whether each database has been built. |
| `--show NAME` | Print a recipe. |
| `--all` | Build every standard database (not your own, and not the ones that ship with `rysy_dl`). |
| `--workers N` | Use N processes. The default, 0, uses one per CPU. Use a smaller number to keep the computer responsive during a long build. |
| `--if-exists insert` or `--if-exists overwrite` | Add to or replace a database that already exists. Without this option, you will be asked. |
| `--nauty-dir DIR` | Look for the `nauty` programs in `DIR`. |

See [cli.md](cli.md#generate-dbs) for more about this and the other commands.
