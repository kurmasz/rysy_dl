# rysy_dl

This Python library supports the creation, storage, curation, selection, customization, and display of combinational circuits used for digital logic exercises. We designed `rysy_dl` specifically for use with PrairieLearn, but we expect it to be helpful in any situation where instructors want to generate a variety of exercises quickly (e.g., "ask-me-another" exercises.[^ask-me-another], or generating multiple versions of a paper-and-pencil quiz). 

The library includes:

* A command-line tool for generating a database of circuits
* Filters to select circuits with desired properties
* Functions to generate a circuit's diagram, Boolean expression, and/or truth table
* Functions to modify circuits

## Motivation and High-Level Approach

It is difficult to randomly generate circuits that are suitable for combinational circuit problems. At a high level there are two main approaches, each with its own shortcomings: 
  1. Simple generation techniques tend to (a) over-sample certain underlying structures and (b) produce "dumb" circuits (e.g., a circuit with an AND gate that has both `X` and `X'` as inputs). One way to avoid these limitations is to 
  2. enumerate all possible circuits then remove the undesirable ones. Defining the filters that identify undesirable circuits is much more straightforward than developing algorithms that randomly generate desirable circuits, however this enumeration approach, however, is time- and space-consuming for small circuits (up to about 5 gates), and intractable for circuits with as few as six gates. 

`rysy_dl` balances the two approaches. The circuit generator enumerates enough circuits to produce a sufficiently large database with a reasonable distribution in a timely manner.[^generation-cost] Users then apply filters to the database and select randomly from among circuits that pass the filters.

Circuits can either be chosen in an "online" or "offline" manner:
    * "Online": one at a time as each exercise instance is instantiated 
    * "Offline" chosen from a question-specific database of circuits created for each exercise  
We choose the offline approach when using PrairieLearn because (1) it keeps the large (200MB) `.sqlite` file out of the course's git repo, and (2) it reduces the work that must be done by the PrairieLearn servers each time a student requests a new question instance. (The pre-generated, per-question databases contain only desirable circuits, so there is no need for filtering when generating a new question instance.)

### Incomplete Enumeration

Our high-level approach is to _conceptually_ enumerate all possible circuits, then filter 
out the ones that are not desirable. Enumerating all the circuits ensures that each underlying structure (i.e., directed acyclic graph) is represented proportionally; however, it is, of course, not tractable to enumerate all possible circuits
(at least for more than 3 or 4 inputs and gates). Therefore, `rysy_dl`'s generator does not actually generate _every_ possible circuit, but instead applies filters at several levels to prune groups of potential circuits that are unlikely to be desirable for exercises. Running the circuit generator produces 
a large but manageable database of circuits that can then be queried  for circuits
that have the specific properties needed for a given question.  


## High-Level Workflow

  1. Install `rysy_dl` and [`nauty`](https://pallini.di.uniroma1.it/) (needed by the circuit generator).  See [Installation](#installation) below for details.
  2. Run `rysy_dl generate-dbs` to generate a large, local database of circuits
  3. Choose and/or define filters for each question. (One common filter is to ensure each circuit has a mix of gates.)
  4. Write question generation code that applies the filters, randomly selects a passing circuit, and 
     inserts it into the question. (The filters can be applied either online or offline.)


## Database Locations and Names

The pypi package comes with a small (5.1MB) database of circuits that new / potential users can use
to try out `rysy_dl`. The package uses this database by default. Users can also request it explicitly using the name `@builtin_gv1_g2-4.sqlite`. 

The package also comes with several recipes that define for larger databases that users can build and use locally.

Databases are normally specified by the `.sqlite` file's path. However, if the name is prefixed with `@`, `rysy_dl` will 
look in `$HOME/.rysy_dl/db`. Users can override this default location by setting the `RYSY_DL_DB_DIR` environment variable.

## Installation

### Step 1: Install `rysy_dl`

```
pip install rysy_dl
```

This installs the `rysy_dl` library along with the `rysy_dl` command-line tool.

(If you prefer to install from source, use `pip install -e path/to/source`)

### Step 2: Install `nauty` (optional)

A circuit's structure can be represented as an acyclic directed graph (DAG). `rysy_dl` uses an external tool called [`nauty`](https://pallini.di.uniroma1.it/) to enumerate these underlying DAGs. You must  install `nauty` in order to build your own database of circuits. (You need not install `nauty` to use a previously-created database.)

* **macOS:** `brew install nauty`
* **Debian/Ubuntu:** `sudo apt install nauty` (this installs the programs as `nauty-geng` and `nauty-directg`; `rysy_dl` finds either name)
* **Arch:** `sudo pacman -S nauty`
* **conda (Linux/macOS):** `conda install -c conda-forge nauty`
* **Windows:** use [WSL](https://learn.microsoft.com/windows/wsl/install), then follow the Debian/Ubuntu instructions. (`rysy_dl` runs `nauty` 
  through `bash`, so it won't run natively on Windows.)
* **From source:** download the tarball from the [nauty home page](https://pallini.di.uniroma1.it/) (or its 
  [mirror](https://users.cecs.anu.edu.au/~bdm/nauty/)), then run `./configure && make` in the unpacked directory.

`rysy_dl` looks for the `geng` and `directg` programs (or `nauty-geng` and `nauty-directg`) in this order:

1. The directory given by `--nauty-dir`.
2. The directory named by the `NAUTY` environment variable.
3. Your `PATH`.

Package managers put the programs on your `PATH`, so no extra setup is needed. If you built `nauty` from source, set `NAUTY` 
to the build directory (e.g., `export NAUTY=$HOME/nauty2_9_3`), pass `--nauty-dir`, or add the build directory to your `PATH`.


### Step 3: Generate a local database (optional)

Run `rysy_dl generate-dbs --list` to see a list of pre-defined circuit databases.

Run `rysy_dl generate-dbs name-of-db` to generate one.

By default, databases will be placed in `$HOME/.rysy_dl/db`. 
You can set `RYSY_DL_DB_DIR` to specify a different default.

See [generate_dbs](docs/generate_dbs.md) for more details and options.


## Online Question Generation

Once you have the desired circuit database set up, simply call `get_random_circuit`, or `get_random_circuit_until` to also apply filters:

```
import rysy_dl
from rysy_dl.circuit_filters import balanced_gate_mix, balanced_truth_table

with rysy_dl.CircuitDatabase("@builtin_gv1_g2-4.sqlite", read_only=True) as db:
      circuit = db.get_random_circuit_until([balanced_gate_mix, balanced_truth_table],
                                            num_inputs=3, num_gates_core=(3,4),
                                            max_attempts=1000)
```

(`get_random_circuit` accepts additional parameters, and you can write your own filters.  See ... for details.)

Once you have a circuit object, you can embed different aspects of that circuit in your question:

* Truth table: `circuit.generate_truth_table(variable_order=['a', 'b', 'c'])`
* Boolean expression:  `exp = circuit.to_expression(format="latex")`
* Circuit diagram, saved to a file: `circuit.save_diagram("circuit.png")`. The extension chooses the format (e.g., `.png`, `.svg`, or `.pdf`).

There are many other functions and options available.  See ... for details.

## Offline Question Generation

Generating questions "offline" means preparing a smaller, question-specific database of circuits. Questions can then draw from this smaller database without need for qualifiers and filters.

For example, this script creates a database named `quiz.sqlite` in the same folder as the script:

```
from rysy_dl import here, selected_circuits_db
from rysy_dl.circuit_filters import balanced_gate_mix, balanced_truth_table

filters = [balanced_gate_mix, balanced_truth_table]
source = "@builtin_gv1_g2-4.sqlite"

with selected_circuits_db(here("quiz.sqlite")) as db:
    db.add_selected(filters, source=source, num_inputs=3, num_gates_core=3, num_circuits=150)
    db.add_selected(filters, source=source, num_inputs=3, num_gates_core=4, num_circuits=150)
```

Run the script once, then ship `quiz.sqlite` with the question. See [questions.md](docs/questions.md) for more details and options.

When choosing a random circuit, use `db.get_random_circuit` instead of `db.get_random_circuit_until`.

## Development

* To set up a development environment:
  ```
  python -m venv venv
  source venv/bin/activate
  pip install -e '.[dev]'
  ```
* To run the unit tests: `python -m pytest`


### Releasing

1. Update `version` in `pyproject.toml`.
2. Build the sdist and wheel: `python -m build`
3. Check them: `python -m twine check dist/*`
4. Upload to TestPyPI first: `python -m twine upload --repository testpypi dist/*`
5. Upload to PyPI: `python -m twine upload dist/*`

## Limitations

* **Size:** The `gv1` databases, including the default database, contain circuits with at most 4 inputs and 5 gates (not counting NOT gates). (The `circuit_templates` databases go up to 7 inputs and 7 gates, but contain only AND gates.) You can [write your own recipe](docs/generate_dbs.md#writing-your-own-recipe) for larger circuits, but the time and space required grow very quickly.
* **Large 5-gate circuits:** The standard recipes for 5-gate circuits allow at most 13 edges (connections between inputs and gates). This keeps the build time reasonable, but leaves out some useful circuits, including about half of the four-term sum-of-products circuits.
* **NOT gates:** The circuit generator places NOT gates only on inputs. Otherwise, inversion comes from NAND and NOR gates.
* **Outputs:** Every generated circuit has exactly one output.

If you run `rysy_dl generate-circuits` directly, use `--output-connections any` to cover every circuit shape. By default, the generator skips circuits whose output gate reads a signal that also feeds another gate, such as `a ^ (ab)'`. (The recipes for the `gv1` databases already use this option.)

## License

MIT -- see [LICENSE](LICENSE).

[^ask-me-another]: An "ask-me-another" exercise is a practice question that students can repeat as often as they like, 
    getting a new, randomly generated variant (here, a different circuit) each time.

[^generation-cost]: A few hours on a personal device while requiring the storage of at most a few gigabytes of data.

[^db-and-pl]: The main challenge with PrairieLearn is that course content is stored in a git repo. Placing a huge database file in a git repo is wasteful because git is optimized for storing and managing versions of text files. In addition, most course content in PrairieLearn is only a few tens of MB. Including a database that is hundreds, or thousands of GB would mean the course would require far more storage resources that are typically budgeted for a single course. 