# rysy_dl

This Python library supports the creation, storage, curation, selection, customization, and display of combinational circuits used for computer organization exercises. We designed `rysy_dl` specifically for use with PrairieLearn, but we expect it to be helpful in any situation where instructors need to generate a variety of exercises quickly (e.g., "ask-me-another" exercises.[^ask-me-another], or generating multiple versions of a paper-and-pencil quiz). 

The library includes:

* A command-line tool for generating a database of circuits
* Filters to select circuits with desired properties
* Functions to generate a circuit's diagram, Boolean expression, and/or truth table
* Functions to modify circuits

## Motivation and High-Level Approach

It is difficult to randomly generate circuits that are suitable for combinational circuit problems. At a high level there are two main approaches, each with its own shortcomings. 
  1. Simple generation techniques tend to (a) over-sample certain underlying structures and (b) produce "dumb" circuits (e.g., a circuit with an AND gate that has both `X` and `X'` as inputs). One way to avoid these limitations is to 
  2. enumerate all possible circuit and remove the undesirable ones. This enumeration approach, however, is time- and space-consuming for small circuits (up to about 5 gates), and intractable for circuits with as few as six gates. 

`rysy_dl` balances the two approaches. The circuit generator enumerates enough circuits to produce a sufficiently large library with a reasonable distribution, and can do so in a few hours on a personal device while requiring the storage of at most a few gigabytes of data. (We then sample this 
resulting database in order to limit the amount of the circuit data is checked into a PrarieLearn courses's git repository to a few MB per question.)

Instead of trying to randomly generate desirable circuits, our approach is to conceptually enumerate all 
possible circuits, then filter 
out the ones that are not desirable. Defining the filters that identify 
undesirable circuits is much more straightforward than finding algorithms that randomly generate desirable circuits. Enumerating all the circuits ensures that each underlying structure is represented proportionally.

Of course, it is not tractable to enumerate all possible circuits
(at least for more than 3 or 4 inputs and gates). Therefore, `rysy_dl`'s generator does not actually generate every possible circuit, but instead applies filters at several levels to prune entire groups of potential circuits that are highly unlikely to be desirable for exercises. Running the circuit generator produces 
a large but manageable database of circuits that can then be queried  for circuits
that have the specific properties needed for a given question.  

`rysy_dl` supports both offline and online question generation.

_Offline_ question generation means generating questions ahead of time --- for example, preparing a pencil-and-paper exams. Offline generation algorithms typically run on personal machines, or in other environments where there are not tight time and space limits. In such environments instructors can maintain a somewhat large (100s of MB) database and generate questions by randomly choosing a circuit from the database that passes a set of filters. Because this process is run offline, it is reasonable to randomly select circuits from the database until one that meets the criteria
set for the problem being generated.

_Online_ question generation is when an online assessment platform, such as PrairieLearn, runs code 
to generate questions on the fly when a student begins an assessment. The challenge in this case is to make sure that (a) the database 
is small enough to be acceptable to the assessment platform [^db-and-pl], and 
(b) the percentage of circuits that pass the filters is large enough that selecting an acceptable circuit can be done quickly (e.g., does not require too many repeated draws).

`rysy_dl` address these online generation challenges by running the filters offline to produce a fixed database of circuits for each question.
Each entry in the database is about 100 bytes, so a database of 10,000 circuits is only about 1MB. Storing 1MB for each of a dozen or so questions meets PrairieLearn's expected resource usage whereas uploading a single multi-GB database does not. In addition, these pre-generated, per-question databases contain only desirable circuits, so there is no need for further filtering at run time and only minimal need for additional  processing.

## High-Level Workflow

Regardless of your specific use case, begin by 

  1. Installing `rysy_dl`,
  2. Installing [`nauty`](https://pallini.di.uniroma1.it/) (needed by the circuit generator)
  2. Running `circuit-generator` to generate a large, local database of circuits

If you are preparing a set of questions offline:

   1. Write python code that calls `get_random_circuit` with the desired set of filters
   2. Insert the resulting circuit into the problem

If you are preparing a PrairieLearn question (or other online question on a platform that won't be happy with a large db file)

   1. Write python code that calls `build_question_db` with the desired set of filters
   2. Place the resulting small question-specific database in the question's data folder
   3. Prepare the question, and have `server.py` call `get_random_circuit` on the question-specific db


## Database Locations and Names

The pypi package comes with a small (5.1MB) database of circuits that new / potential users can use
to try out `rysy_dl`. Access this database using the name `@builtin_circuit_templates_n3-8.sqlite`. 

To avoid the hard-coding of local database names (which can complicate the sharing of questions), 
`rysy_dl` will look in the directory specified by the `RYSY_DL_DB_DIR` environment variable for 
databases whose names begin with `@`. If `RYSY_DL_DB_DIR` is not set, the library will look in `$HOME/.rysy_dl/db`.

`rysy_dl` first looks in the package's own `db` directory for files beginning with `@`. However, every builtin
database will begin with `builtin_`. Furthermore, `rysy_dl` will raise an error if a user attempts to create
a database whose name begins with `@builtin_`.


# STOP HERE



 The challenge 
is to find a balance between 
   * The size of the circuit database and
   * The amount of work to be done "live" when generating a new exercise for a student.

The number of possible circuits grows exponentially. It is not possible to enumerate them all, 
much less store all of the good ones inside a content tool like PrairieLearn.  
At the same time, the process of repeatedly generating 
random circuits until one is judged to be good is too time and resource intensive to be done 
in real time as students work through an assignment. 

`rysy_dl` balances these two concerns by breaking circuit generation into two phases:

* An offline _enumeration_ phase that builds a database containing one example circuit for each possible underlying graph. 
* A _gate assignment_ phase where gates are randomly assigned to a circuit randomly selected from the database.

By starting with a circuit in the database, we know we have a suitable base (e.g., a circuit with a reasonable number of
sources, and where all the gates have a reasonable fan-in and fan-out). Gates are assigned "live" when the student 
opens an assessment; but, the expected number of random gate assignments generated before finding one that produces a "good" circuit is small.  
In addition, the process of (approximately) producing a uniform distribution of gate assignments is much more straightforward than the process
of randomly producing a random circuit structure (i.e., the underlying DAG) with a uniform distribution.

## Terms
  * _graph_ / _digraph_: The raw directed acyclic graph (DAG) that underlies a circuit. No gates have been assigned to nodes.
  * _netlist_: A `networkx` graph object with sources and gates assigned to nodes.
  * _circuit_: An instance of the `Circuit` class. The `Circuit` class is a "thin" class that 
    delegates to functions in various circuit-related modules. Tools like PrairieLearn will primarily interact
    with `Circuit` objects.


## Installation

`rysy_dl` requires Python 3.9 or greater.

```
pip install rysy_dl
```

This installs the `rysy_dl` library along with the `rysy_dl` command-line tool.

### `nauty`

The circuit generator ensures a uniform distribution of circuit structures by using an external tool called [`nauty`](https://pallini.di.uniroma1.it/) 
to enumerate the underlying DAGs. You must  install `nauty` in order to build your own database of graphs. (You don't need it just to use a previously-created database.)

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


## Setup and Testing

* To set up a development environment:
  ```
  python -m venv venv
  source venv/bin/activate
  pip install -e '.[dev]'
  ```
* To run the unit tests: `python -m pytest`


## Releasing

1. Update `version` in `pyproject.toml`.
2. Build the sdist and wheel: `python -m build`
3. Check them: `python -m twine check dist/*`
4. Upload to TestPyPI first: `python -m twine upload --repository testpypi dist/*`
5. Upload to PyPI: `python -m twine upload dist/*`

## PrairieLearn

PrairieLearn Questions use `rysy_dl` from their `server.py`. PrairieLearn puts the course's `serverFilesCourse` directory on
the Python path, so installing `rysy_dl` into `serverFilesCourse` makes the library available to all questions in the course.
A question can also ship its own small database of circuits chosen for it; see [docs/questions.md](docs/questions.md).

PrairieLearn's Python environment already includes `rysy_dl`'s runtime dependencies (`networkx`, `matplotlib`,
`schemdraw`, and `Pillow`), so only `rysy_dl` itself must be installed (`--no-deps`). (`cairosvg` is used only by a
debugging tool and isn't needed in PrairieLearn.)

The precise installation method depends on whether the user is modifying `rysy_dl`, or simply using the published package.

All of the options below require [Docker](https://www.docker.com/). They run commands inside the
`prairielearn/prairielearn` image so that the result matches the environment questions run in.

### Installing a release from PyPI

For users who do not intend to modify `rysy_dl`, simply run

```
docker run --rm -v /path/to/course:/course prairielearn/prairielearn \
  uv pip install --target /course/serverFilesCourse --no-deps rysy_dl==<version>
```

then commit `serverFilesCourse/rysy_dl` and `serverFilesCourse/rysy_dl-<version>.dist-info`.
(`serverFilesCourse/bin/rysy_dl` and `serverFilesCourse/.lock` are not needed and can be deleted.)  `/path/to/course` is the absolute path name of the cloned git repo for the course in question.

To update, first delete `serverFilesCourse/rysy_dl` and `serverFilesCourse/rysy_dl-*.dist-info`, then run the docker
command again with the new version. (`uv` does not remove files that the new version no longer contains.)

If you have a copy of this repository, `scripts/pl_course.sh` does all of this for you:

```
scripts/pl_course.sh install /path/to/course rysy_dl==<version>
```

### Installing from source (e.g., a fork)

If you have cloned this repository and want to install from source into a course, 
run this command from the repository's root:

```
scripts/pl_course.sh install /path/to/course .
```

This builds a package from the clone (exactly as it would be built for PyPI) and installs it the same way
as a release, replacing any previous copy in the course. Note that it builds from the files in the
clone, including uncommitted changes. The source may also be a git URL, e.g.,
`git+https://github.com/<you>/rysy_dl.git@<tag>`.

### Testing a development copy with a local PrairieLearn

If you are developing `rysy_dl` and want to run it in "editable" mode together a local instance of PrairieLearn, run

```
scripts/pl_course.sh dev /path/to/course
```

This command launches the docker command to run PrairieLearn locally.  (See https://docs.prairielearn.com/installing/#running-instructions for details.)

When launching the docker container, the `pl_course` script mounts `src/rysy_dl` over the course's `serverFilesCourse/rysy_dl`,
hiding any "installed" copy and using your "live" copy instead. If the course doesn't have
`serverFilesCourse/rysy_dl`, Docker creates an empty directory there as a mount point; don't commit it.
If your changes don't show up, restart the container.

Note: `pl_course.sh` does not handle advanced configurations such as multiple courses, external graders, or workspaces. To use
those features in dev mode, add  `-v path_to_rysy_dl/src/rysy_dl:/course/serverFilesCourse/rysy_dl` to your launch script.

Using source directly rather than a built package, won't catch packaging mistakes
(e.g., a file missing from `[tool.setuptools.package-data]`). Before releasing, install into a test course
with `scripts/pl_course.sh install` at least once.

On Linux, files created by Docker in the course directory may be owned by `root`.

## Limitations

The generation algorithm skips circuits where the output gate has both as an input and a sub-circuit that depends on X. 

The generation algorithm iterates over all n-node DAGs (including disconnected DAGs), then adds an additional node whose inputs are all the nodes with out-degree 0. This ensures that there is only one output.  However, it means that a source X is only an input to this last gate if it is not an input to any other gate. This algorithm will generate, for example, `AB + C`, but will not generate `AB + A + C`

Addressing this limitation will add considerably to the runtime.

  * Option 1: Iterate over all DAGs of size `n` instead of `n - 1`, then filter out any DAGs with more than
    one sink. When enumerating circuits where the number of inputs plus the number of gates is 9, this approach would mean 3.2 billion DAGs instead of 20 million.
  * Option 2: Iterate over all possible combinations of gates with out-degree >= 0 to be used as inputs to
    the output gate. This approach would possibly generate isomorphic circuits that would then need to be detected and removed.

We decided to avoid this expense because most of the circuits generated in this manner would not be particularly "interesting" for exercises. Any circuit where X and a subcircuit that depends on X are inputs to the final gate can be trivially simplified.  For example `X + G(X, ...) = X + G(0, ....)`.

## License

MIT -- see [LICENSE](LICENSE).

[^ask-me-another]: An "ask-me-another" exercise is a practice question that students can repeat as often as they like, 
    getting a new, randomly generated variant (here, a different circuit) each time.

[^db-and-pl]: The main challenge with PrairieLearn is that course content is stored in a git repo. Placing a huge database file in a git repo is wasteful because git is optimized for storing and managing versions of text files. In addition, most course content in PrairieLearn is only a few tens of MB. Including a database that is hundreds, or thousands of GB would mean the course would require far more storage resources that are typically budgeted for a single course. 