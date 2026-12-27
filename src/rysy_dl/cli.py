"""
cli.py

Command-line interface for circuit_generator.

:copyright: 2026, Zachary Kurmas
"""

import argparse
import logging
import os
import pickle
import random
import sys
import time
from . import circuit_database
from . import circuit_filters
from .circuit_generator import DEFAULT_ALL_GATE_ASSIGNMENT_FILTERS, generate_circuits_in_ranges, plan_dag_sizes
from .circuit_filters import no_redundant_gate_inputs
from .circuit_analyzer import circuit_to_expression
from .circuit_layout import layout_circuit
from . import db as db_names
from .db import DEFAULT_DB_PATH, check_not_builtin, db_not_found_message, resolve_db_path
from .logging_config import PROGRESS
from rysy_dl import circuit_generator

#
# Logging setup
#

logging.getLogger("matplotlib.font_manager").setLevel(logging.WARNING)
logging.getLogger("PIL.PngImagePlugin").setLevel(logging.WARNING)

LOG_LEVELS = {
    'debug': logging.DEBUG,
    'info': logging.INFO,
    'progress': PROGRESS,
    'warning': logging.WARNING,
    'error': logging.ERROR,
    'critical': logging.CRITICAL,
}


def _int_range(text):
    """argparse/config type for an inclusive range: "N" (just N) or "MIN-MAX". Returns (MIN, MAX)."""
    lo, sep, hi = str(text).partition('-')
    try:
        low, high = (int(lo), int(hi)) if sep else (int(lo), int(lo))
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected an integer or a MIN-MAX range, got {text!r}")
    if low > high:
        raise argparse.ArgumentTypeError(f"range {text!r} is empty (MIN is larger than MAX)")
    return low, high


GENERATE_CIRCUITS_DEFAULTS = {
    'db_name': None,
    'num_inputs': (2, 4),
    'num_gates': (2, 4),
    'max_nodes': None,
    'max_edges': None,
    'max_extra_edges': None,
    'min_fan_in': 2,
    'max_fan_in': 6,
    'min_fan_out': 1,
    'max_fan_out': 5,
    'gate_assignment': 'random',
    'not_gates': 'none',
    'output_connections': 'sinks',
    'reject_redundant_inputs': False,
    'show_graphs': False,
    'output_dir': 'temp_out',
    'nauty_dir': None,
    'if_exists': None,
    'dry_run': False,
    'status_interval': 10.0,
    'workers': 1,
}

GENERATE_CIRCUITS_CHOICES = {
    'gate_assignment': ['random', 'all', 'and-only'],
    'not_gates': ['none', 'random', 'all'],
    'output_connections': ['sinks', 'any'],
}

GENERATE_CIRCUITS_TYPES = {
    'num_inputs': _int_range,
    'num_gates': _int_range,
    'max_nodes': int,
    'max_edges': int,
    'max_extra_edges': int,
    'min_fan_in': int,
    'max_fan_in': int,
    'min_fan_out': int,
    'max_fan_out': int,
    'gate_assignment': str,
    'not_gates': str,
    'output_connections': str,
    'reject_redundant_inputs': bool,
    'show_graphs': bool,
    'output_dir': str,
    'nauty_dir': str,
    'db_name': str,
    'if_exists': str,
    'dry_run': bool,
    'status_interval': float,
    'workers': int,
}

TRUE_STRINGS = ('true', 'yes', 'on', '1')
FALSE_STRINGS = ('false', 'no', 'off', '0')


def parse_config_file(path):
    """Parse a config file of 'key: value' (or 'key = value') lines, one
    per line. Blank lines and lines starting with '#' are ignored."""
    config = {}
    with open(path) as f:
        for lineno, line in enumerate(f, start=1):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            for sep in (':', '='):
                if sep in line:
                    key, _, value = line.partition(sep)
                    break
            else:
                print(f"Error in config file '{path}', line {lineno}: expected 'key: value' or 'key = value'", file=sys.stderr)
                sys.exit(1)
            config[key.strip().replace('-', '_')] = value.strip()
    return config


def _coerce(name, raw, expected_type, path):
    if expected_type is bool:
        low = raw.lower()
        if low in TRUE_STRINGS:
            return True
        if low in FALSE_STRINGS:
            return False
        print(f"Error in config file '{path}': '{name}' must be one of "
              f"{TRUE_STRINGS + FALSE_STRINGS}, got {raw!r}", file=sys.stderr)
        sys.exit(1)
    if expected_type is int:
        try:
            return int(raw)
        except ValueError:
            print(f"Error in config file '{path}': '{name}' must be an integer, got {raw!r}", file=sys.stderr)
            sys.exit(1)
    if expected_type is float:
        try:
            return float(raw)
        except ValueError:
            print(f"Error in config file '{path}': '{name}' must be a number, got {raw!r}", file=sys.stderr)
            sys.exit(1)
    if expected_type is _int_range:
        try:
            return _int_range(raw)
        except argparse.ArgumentTypeError as e:
            print(f"Error in config file '{path}': '{name}': {e}", file=sys.stderr)
            sys.exit(1)
    return raw


def apply_config_file(args, defaults, types, positional=()):
    """Fill in any argument left unset on the command line (i.e. still None)
    from a config file, falling back to `defaults` if the config file
    doesn't set it either. Command-line values always win."""
    config = {}
    if args.config is not None:
        try:
            config = parse_config_file(args.config)
        except (FileNotFoundError, PermissionError) as e:
            print(f"Error reading config file '{args.config}': {e}", file=sys.stderr)
            sys.exit(1)

        known = set(defaults) | set(positional)
        for name in config:
            if name not in known:
                print(f"Warning: unrecognized key '{name}' in config file '{args.config}'", file=sys.stderr)

    for name, default in defaults.items():
        if getattr(args, name) is None:
            if name in config:
                setattr(args, name, _coerce(name, config[name], types[name], args.config))
            else:
                setattr(args, name, default)

    for name in positional:
        if getattr(args, name) is None:
            if name in config:
                setattr(args, name, _coerce(name, config[name], types[name], args.config))
            else:
                print(f"Error: '{name}' must be given on the command line or in the config file", file=sys.stderr)
                sys.exit(1)


def cmd_generate_circuits(args):
    apply_config_file(args, GENERATE_CIRCUITS_DEFAULTS, GENERATE_CIRCUITS_TYPES)
    if not args.dry_run and args.db_name is None:
        print("Error: 'db_name' must be given on the command line or in the config file", file=sys.stderr)
        sys.exit(1)

    for name, choices in GENERATE_CIRCUITS_CHOICES.items():
        if getattr(args, name) not in choices:
            print(f"Error: '{name}' must be one of {choices}, got {getattr(args, name)!r}", file=sys.stderr)
            sys.exit(1)

    if args.if_exists is not None and args.if_exists not in ('insert', 'overwrite'):
        print(f"Error: 'if_exists' must be one of ['insert', 'overwrite'], got {args.if_exists!r}", file=sys.stderr)
        sys.exit(1)

    if args.status_interval <= 0:
        print(f"Error: 'status_interval' must be greater than 0, got {args.status_interval!r}", file=sys.stderr)
        sys.exit(1)

    for name in ('num_inputs', 'num_gates'):
        if getattr(args, name)[0] < 1:
            print(f"Error: '{name}' must be at least 1, got {getattr(args, name)!r}", file=sys.stderr)
            sys.exit(1)
    if args.max_nodes is not None and args.max_nodes < 2:
        print(f"Error: 'max_nodes' must be at least 2, got {args.max_nodes!r}", file=sys.stderr)
        sys.exit(1)

    if args.max_edges is not None and args.max_edges < 1:
        print(f"Error: 'max_edges' must be at least 1, got {args.max_edges!r}", file=sys.stderr)
        sys.exit(1)
    if args.max_extra_edges is not None and args.max_extra_edges < 0:
        print(f"Error: 'max_extra_edges' must be at least 0, got {args.max_extra_edges!r}", file=sys.stderr)
        sys.exit(1)

    if args.workers < 0:
        print(f"Error: 'workers' must be 0 (one per CPU) or more, got {args.workers!r}", file=sys.stderr)
        sys.exit(1)
    if args.workers != 1 and args.show_graphs:
        print("Error: 'show_graphs' needs workers 1 (it waits for a keypress after each circuit)", file=sys.stderr)
        sys.exit(1)

    if args.reject_redundant_inputs and args.gate_assignment != 'all':
        print("Error: 'reject_redundant_inputs' requires gate_assignment 'all'", file=sys.stderr)
        sys.exit(1)

    # Check before creating or prompting about the database.
    if not plan_dag_sizes(args.num_inputs, args.num_gates, args.max_nodes):
        print(f"Error: no circuits have {args.num_inputs[0]}-{args.num_inputs[1]} inputs and "
              f"{args.num_gates[0]}-{args.num_gates[1]} gates"
              + (f" with at most {args.max_nodes} nodes" if args.max_nodes is not None else ""), file=sys.stderr)
        sys.exit(1)

    run_options = dict(
        num_sources=args.num_inputs,
        num_gates=args.num_gates,
        max_nodes=args.max_nodes,
        max_edges=args.max_edges,
        max_extra_edges=args.max_extra_edges,
        min_num_inputs=args.min_fan_in,
        max_num_inputs=args.max_fan_in,
        min_num_outputs=args.min_fan_out,
        max_num_outputs=args.max_fan_out,
        gate_assignment=args.gate_assignment,
        not_gates=args.not_gates,
        output_connections=args.output_connections,
        # None lets generate_circuits choose its defaults for the gate assignment.
        circuit_filters=(DEFAULT_ALL_GATE_ASSIGNMENT_FILTERS + (no_redundant_gate_inputs,)
                         if args.reject_redundant_inputs else None),
        display_circuits=args.show_graphs,
        output_dir=args.output_dir,
        nauty_dir=args.nauty_dir,
        status_interval=args.status_interval,
        workers=args.workers,
    )

    if args.dry_run:
        start = time.perf_counter()
        _run_generate(db=None, dry_run=True, **run_options)
        print(f"Finished in {_format_duration(time.perf_counter() - start)} (dry run: no database written)")
        return

    _prepare_output_db(args.db_name, args.if_exists)
    # Timed from here, so time spent answering the insert/overwrite prompt isn't counted.
    start = time.perf_counter()
    with circuit_database.CircuitDatabase(args.db_name) as db:
        build_id = db.start_build('generate-circuits', _generate_settings(args, run_options),
                                  recipe=_read_recipe(args.config))
        total = _run_generate(db=db, **run_options)
        elapsed = time.perf_counter() - start
        db.finish_build(build_id, total, run_seconds=round(elapsed, 1))
    message = f"Finished in {_format_duration(elapsed)}"
    db_path = resolve_db_path(args.db_name)
    if os.path.exists(db_path):   # measured after closing, so everything has been written
        message += f"; {db_path} is {_format_size(os.path.getsize(db_path))}"
    print(message)


# The generate-circuits settings a database's build record keeps: the ones that decide which
# circuits it holds, plus workers (to make sense of the run time). Display and file options are left out.
_RECORDED_GENERATE_SETTINGS = (
    'num_inputs', 'num_gates', 'max_nodes', 'max_edges', 'max_extra_edges', 'min_fan_in', 'max_fan_in',
    'min_fan_out', 'max_fan_out', 'gate_assignment', 'not_gates', 'output_connections',
    'reject_redundant_inputs', 'workers',
)


def _generate_settings(args, run_options):
    """The settings a generate-circuits build record keeps (see `_RECORDED_GENERATE_SETTINGS`), with
    the circuit filters that ran and the config file's name, if one was used."""
    settings = {name: getattr(args, name) for name in _RECORDED_GENERATE_SETTINGS}
    filters = run_options['circuit_filters']
    if filters is None:   # generate_circuits' own choice; see its circuit_filters parameter
        filters = DEFAULT_ALL_GATE_ASSIGNMENT_FILTERS if args.gate_assignment == 'all' else ()
    settings['circuit_filters'] = [f.__name__ for f in filters]
    if args.config is not None:
        settings['config'] = os.path.basename(args.config)
    return settings


def _read_recipe(config_path):
    """The text of the config file, to keep in the build record, or None if there isn't one."""
    if config_path is None:
        return None
    with open(config_path, encoding='utf-8') as f:
        return f.read()


def _format_duration(seconds):
    """'4.2s', '3m 07s', or '2h 05m 09s'."""
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, secs = divmod(round(seconds), 60)
    if minutes < 60:
        return f"{minutes}m {secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m {secs:02d}s"


def _format_size(num_bytes):
    """'512 B', '24.0 KB', '4.4 MB', ... (powers of 1024, as `ls -lh` shows them)."""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    size = float(num_bytes)
    for unit in ('KB', 'MB', 'GB', 'TB'):
        size /= 1024
        if size < 1024 or unit == 'TB':
            return f"{size:.1f} {unit}"


def _prepare_output_db(db_name, if_exists):
    """
    Make sure the database a command writes to exists and has the schema. If it already exists,
    `if_exists` says what to do: 'insert' (keep its circuits and add to them) or 'overwrite'
    (start again from an empty database). If `if_exists` is None, ask the user, who may also quit.
    `db_name` may be an '@' name (see `rysy_dl.db.resolve_db_path`), but not an '@builtin_' one.
    """
    try:
        check_not_builtin(db_name)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    if os.path.exists(resolve_db_path(db_name)):
        if if_exists == 'insert':
            answer = 'i'
        elif if_exists == 'overwrite':
            answer = 'o'
        else:
            answer = None
            while answer not in ('i', 'o', 'q'):
                answer = input(
                    f"Database '{db_name}' already exists. "
                    f"(I)nsert into it, (O)verwrite it, or (Q)uit? "
                ).strip().lower()[:1]
            if answer == 'q':
                print("Quitting: database already exists and user chose not to proceed.")
                # Exit non-zero so scripts that run several commands can stop.
                sys.exit(1)
        if answer == 'o':
            os.remove(resolve_db_path(db_name))
            circuit_database.create(db_name)
    else:
        circuit_database.create(db_name)


def _run_generate(**options):
    """Run `generate_circuits_in_ranges`, reporting nauty and setting problems as errors.
    Returns how many circuits it generated."""
    try:
        return generate_circuits_in_ranges(**options)
    except (NotADirectoryError, FileNotFoundError, PermissionError) as e:
        print(f"Error: nauty setup problem: {e}", file=sys.stderr)
        sys.exit(1)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_layout(args):
    try:
        with open(args.pkl_file, 'rb') as f:
            graph = pickle.load(f)
    except (FileNotFoundError, PermissionError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    import schemdraw
    schemdraw.use('matplotlib')
    print(circuit_to_expression(graph))
    diagram = layout_circuit(graph)
    diagram.draw()


# view-circuits and select-circuits options that restrict which circuits are used: one per
# keyword of CircuitDatabase.get_random_entry / iterate_entries, mapped to its --help description.
VIEW_CIRCUITS_FILTERS = {
    'num_gates_core': 'number of gates, not counting NOT gates',
    'num_gates_total': 'number of gates, including NOT gates',
    'num_inputs': 'number of input variables',
    'depth': 'length of the longest path from an input to the output',
    'max_indegree': 'largest fan-in of any gate',
    'max_gate_outdegree': 'largest fan-out of any gate',
    'max_input_outdegree': 'largest fan-out of any input variable',
    'gate_type_mask': 'gate_type_mask bitmask (see circuit_database.GATE_BITS)',
    'max_shared_subcircuit_depth': 'depth of the deepest gate whose output feeds more than one gate (0 if none)',
}


def _int_or_range(text):
    """argparse type for a view-circuits filter: an int (exact match) or MIN-MAX (inclusive range)."""
    lo, sep, hi = text.partition('-')
    try:
        return (int(lo), int(hi)) if sep else int(lo)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected an integer or a MIN-MAX range, got {text!r}")


def cmd_view_circuits(args):
    filters = {name: getattr(args, name) for name in VIEW_CIRCUITS_FILTERS}
    if args.id is not None and any(value is not None for value in filters.values()):
        print("Error: --id can't be combined with filter options", file=sys.stderr)
        sys.exit(1)

    try:
        # Imported only here: on import it creates a matplotlib figure, which on macOS makes the
        # process a GUI app (a Dock icon). Imported at the top of this module, that happened in
        # every run -- and in every generate-circuits --workers process, since each one imports
        # this module.
        from . import circuit_generator_display

        with circuit_database.CircuitDatabase(args.db_name) as db:
            if args.id is not None:
                record = db.get_entry(args.id)
                if record is None:
                    print(f"Error: no circuit with id {args.id} in '{args.db_name}'", file=sys.stderr)
                    sys.exit(1)
                records = [record]
            else:
                records = db.iterate_entries(**filters)

            num_shown = 0
            for record in records:
                num_shown += 1
                netlist = record['netlist']

                # circuit_generator.assign_gates_randomly(netlist)
                # The id is shown in the title so it can be passed to --id later to redisplay this same circuit.
                if circuit_generator_display.show_netlist(netlist, title_prefix=f"id={record['id']}"):
                    print(" .")
                    break

            if num_shown == 0:
                print(f"No circuits in '{db.db_path}' match the given filters")
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


# What select-circuits --netlist-filter can name: every public function defined in
# circuit_filters (each takes a netlist and returns True if it is acceptable), by name.
NETLIST_FILTERS = {
    name: value for name, value in vars(circuit_filters).items()
    if callable(value) and not name.startswith('_')
    and getattr(value, '__module__', None) == circuit_filters.__name__
}


def _netlist_filter(text):
    """argparse type for --netlist-filter: the name of a function in NETLIST_FILTERS ('-' may stand for '_')."""
    name = text.replace('-', '_')
    if name not in NETLIST_FILTERS:
        raise argparse.ArgumentTypeError(
            f"unknown netlist filter {text!r} (choose from {', '.join(sorted(NETLIST_FILTERS))})")
    return name


def _positive_int(text):
    """argparse type for an integer that must be at least 1."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected an integer, got {text!r}")
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {value}")
    return value


def cmd_select_circuits(args):
    column_filters = {name: getattr(args, name) for name in VIEW_CIRCUITS_FILTERS}
    netlist_filters = [NETLIST_FILTERS[name] for name in args.netlist_filter or ()]
    source = DEFAULT_DB_PATH if args.source is None else resolve_db_path(args.source)

    if args.seed is not None and args.max_circuits is None:
        print("Error: --seed is only used with --max-circuits", file=sys.stderr)
        sys.exit(1)
    # Check before prompting about db_name: overwriting it must never delete the source.
    if not os.path.exists(source):
        print(f"Error: {db_not_found_message(args.source or source)}", file=sys.stderr)
        sys.exit(1)
    dest = resolve_db_path(args.db_name)
    if os.path.exists(dest) and os.path.samefile(source, dest):
        print(f"Error: '{args.db_name}' is the source database; choose a different output database",
              file=sys.stderr)
        sys.exit(1)

    seed = args.seed
    if args.max_circuits is not None and seed is None:
        # Choose the seed here rather than leaving it to chance, so it can be reported: running
        # again with --seed gives the same circuits.
        seed = random.randrange(2 ** 31)

    _prepare_output_db(args.db_name, args.if_exists)
    try:
        counts = circuit_database.select_circuits(
            source, args.db_name, netlist_filters, max_circuits=args.max_circuits, seed=seed,
            **column_filters)
    except (FileNotFoundError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Added {counts.num_selected} circuits to '{args.db_name}'")
    print(f"  {counts.num_matched} circuits in '{source}' match the column filters")
    if counts.num_examined < counts.num_matched:
        print(f"  {counts.num_selected} of {counts.num_examined} examined in random order passed every "
              f"netlist filter (stopped at --max-circuits {args.max_circuits})")
    else:
        print(f"  {counts.num_selected} of them passed every netlist filter")
    if args.max_circuits is not None:
        print(f"  seed: {seed} (run with --seed {seed} to choose the same circuits again)")

    if counts.num_selected == 0:
        print("Warning: no circuits passed the filters", file=sys.stderr)
    elif args.max_circuits is not None and counts.num_selected < args.max_circuits:
        print(f"Warning: only {counts.num_selected} circuits passed the filters, fewer than "
              f"--max-circuits {args.max_circuits}", file=sys.stderr)


def cmd_generate_dbs(args):
    if args.list:
        _list_recipes()
        return
    if args.show is not None:
        try:
            print(db_names.find_recipe(args.show)[1].read_text(), end='')
        except db_names.RecipeError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
        return
    if args.all:
        if args.names:
            print("Error: give either names or --all, not both", file=sys.stderr)
            sys.exit(1)
        names = [name for name in db_names.standard_recipes() if not name.startswith(db_names.BUILTIN_PREFIX)]
    else:
        names = args.names
    if not names:
        print("Error: name the databases to build, or use --all (see --list for the recipes)", file=sys.stderr)
        sys.exit(1)

    # Check every name before building any, so a typo in the last name doesn't stop a long run late.
    recipes = []
    for text in names:
        try:
            name, recipe = db_names.find_recipe(text)
        except db_names.RecipeError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
        if name.startswith(db_names.BUILTIN_PREFIX):
            print(f"Error: {name} ships with rysy_dl, so it isn't built here. (In a source checkout, "
                  f"scripts/generate_builtin_dbs.sh rebuilds it.)", file=sys.stderr)
            sys.exit(1)
        recipes.append((name, recipe))

    for name, recipe in recipes:
        db_name = f"@{name}.sqlite"
        print(f"Building {resolve_db_path(db_name)} from {recipe}")
        gc_argv = ['generate-circuits', '--config', str(recipe), '--workers', str(args.workers), db_name]
        if args.if_exists is not None:
            gc_argv += ['--if-exists', args.if_exists]
        if args.nauty_dir is not None:
            gc_argv += ['--nauty-dir', args.nauty_dir]
        gc_args = build_parser().parse_args(gc_argv)
        gc_args.func(gc_args)


def _recipe_summary(path):
    """A recipe's first comment line, which describes the database it builds."""
    for line in path.read_text().splitlines():
        text = line.strip().lstrip('#').strip()
        if line.strip().startswith('#'):
            return text
        if line.strip() and not line.strip().startswith('#'):
            break
    return ''


def _list_recipes():
    """Print every recipe: its name, then what its database holds and whether it has been built,
    indented below it, with a blank line after each."""
    def show(name, path, status):
        print(f"    {name}")
        print(f"        {_recipe_summary(path)}")
        if status:
            print(f"        {status}")
        print()

    def built(name):
        db_path = resolve_db_path(f"@{name}.sqlite")
        return f"built: {db_path}" if os.path.exists(db_path) else "not built yet"

    standard = db_names.standard_recipes()
    shipped = {name: path for name, path in standard.items() if name.startswith(db_names.BUILTIN_PREFIX)}
    print(f"Standard databases (recipes in {db_names.RECIPE_DIR}):")
    for name, path in standard.items():
        if name not in shipped:
            show(name, path, built(name))
    user = db_names.user_recipes()
    print(f"Your databases (recipes in {db_names.user_db_dir()}):")
    if not user:
        print("    (none)\n")
    for name, path in user.items():
        problem = db_names.recipe_problem(name)
        show(name, path, f"can't be used: {problem}. Rename it." if problem else built(name))
    print("Databases that ship with rysy_dl (recipes shown for reference; not built here):")
    for name, path in shipped.items():
        show(name, path, None)
    print("Build one with: rysy_dl generate-dbs NAME, or every standard one with --all. "
          "See a recipe with: rysy_dl generate-dbs --show NAME")


def cmd_db_info(args):
    for i, name in enumerate(args.db_names or [None]):
        if i:
            print()
        try:
            with circuit_database.CircuitDatabase(name, read_only=True) as db:
                path, sizes, history = db.db_path, db.count_by_size(), db.build_history()
        except (FileNotFoundError, ValueError) as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
        total = sum(count for _, _, count in sizes)
        print(f"{path} ({_format_size(os.path.getsize(path))}): {total:,} circuit" + ("" if total == 1 else "s"))
        if sizes:
            print("    inputs  gates  circuits")
            for num_inputs, num_gates, count in sizes:
                print(f"    {num_inputs:6}  {num_gates:5}  {count:8,}")
        print()
        if history:
            print("How it was built:")
            for line in _build_history_lines(history, indent="  "):
                print(line)
        else:
            print("No build history recorded (it was built before rysy_dl kept one, or other than by "
                  "generate-circuits, select_circuits, or selected_circuits_db).")


def _build_history_lines(history, indent):
    """The lines `db-info` prints for a database's build history (see
    `CircuitDatabase.build_history`), including the history of any database it was selected from."""
    lines = []
    for number, build in enumerate(history, start=1):
        when = _format_time(build['started'])
        if build['finished'] is None:
            outcome = "did not finish"
        else:
            added = build['circuits_added']
            outcome = "finished" if added is None else f"added {added:,} circuit" + ("" if added == 1 else "s")
            if build['run_seconds'] is not None:
                outcome += f" in {_format_duration(build['run_seconds'])}"
        lines.append(f"{indent}{number}. {build['tool']}, {when}, rysy_dl {build['rysy_dl_version']}: {outcome}")
        inner = indent + "   "
        settings = build['settings']
        for key, value in settings.items():
            if key not in ('source_history', 'config'):
                lines.append(f"{inner}{key}: {_format_setting(value)}")
        for key, value in (build['results'] or {}).items():
            lines.append(f"{inner}{key}: {_format_setting(value)}")
        if build['recipe'] is not None:
            lines.append(f"{inner}recipe" + (f" ({settings['config']})" if 'config' in settings else "") + ":")
            lines.extend(f"{inner}  | {line}".rstrip() for line in build['recipe'].splitlines())
        if 'source_history' in settings:
            if settings['source_history']:
                lines.append(f"{inner}How {settings['source']} was built:")
                lines.extend(_build_history_lines(settings['source_history'], inner + "  "))
            else:
                lines.append(f"{inner}No build history recorded for {settings['source']}.")
    return lines


def _format_time(iso_time):
    """'2026-12-14 15:02' from a build record's ISO 8601 time."""
    return iso_time[:16].replace('T', ' ')


def _format_setting(value):
    """A build setting as db-info shows it: a range [A, B] as 'A-B' (or 'A' if they're equal), a
    list as comma-separated items, a dict as 'key=value' pairs, None as 'none'."""
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        if len(value) == 2 and all(isinstance(v, int) and not isinstance(v, bool) for v in value):
            return str(value[0]) if value[0] == value[1] else f"{value[0]}-{value[1]}"
        return ", ".join(_format_setting(v) for v in value) if value else "none"
    if isinstance(value, dict):
        return ", ".join(f"{k}={_format_setting(v)}" for k, v in value.items()) if value else "none"
    return str(value)


def cmd_upgrade_db(args):
    failed = False
    for db_name in args.db_names:
        try:
            changes = circuit_database.upgrade(db_name)
        except (FileNotFoundError, ValueError, RuntimeError) as e:
            print(f"Error: {e}", file=sys.stderr)
            failed = True
            continue
        if changes:
            print(f"{db_name}: {'; '.join(changes)}")
        else:
            print(f"{db_name}: already up to date")
    if failed:
        sys.exit(1)


def build_parser():
    """The argument parser for every rysy_dl command."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        '--log-level',
        type=str,
        default='warning',
        choices=['debug', 'info', 'progress', 'warning', 'error', 'critical'],
        help='Logging level (default: warning)',
    )
    subparsers = parser.add_subparsers(dest='command', required=True)

    gc_parser = subparsers.add_parser('generate-circuits', help='Exhaustively generate combinatorial circuits')
    gc_parser.add_argument('db_name', type=str, nargs='?', default=None,
                            help='Path to the sqlite database where generated circuits are recorded; '
                                 '"@name.sqlite" puts a new database in RYSY_DL_DB_DIR (default ~/.rysy_dl/db). '
                                 'If it already exists, you will be prompted to insert, overwrite, or quit. '
                                 'May instead be given as "db_name" in --config. Not required with --dry-run.')
    gc_parser.add_argument('--config', type=str, default=None,
                            help='Path to a file of "key: value" parameters, one per line, using the same names '
                                 'as these options (e.g. "num_gates: 3-5", "min_fan_in: 3"). Lines starting with "#" '
                                 'are ignored. Command-line arguments override values from this file.')
    gc_parser.add_argument('--num-inputs', type=_int_range, default=None, metavar='N|MIN-MAX',
                           help='Number of input variables (source nodes), e.g. 3 or 2-5 (default: 2-4)')
    gc_parser.add_argument('--num-gates', type=_int_range, default=None, metavar='N|MIN-MAX',
                           help='Number of gates, including the output gate but not inserted NOT gates '
                                '(the num_gates_core column), e.g. 4 or 3-5 (default: 3-4)')
    gc_parser.add_argument('--max-nodes', type=int, default=None,
                           help='Leave out circuits with more than this many inputs + gates. The circuit size, '
                                'not the number of inputs, is what makes enumeration expensive (default: no limit)')
    gc_parser.add_argument('--max-edges', type=int, default=None,
                           help='Leave out circuits with more than this many edges (wires between inputs and '
                                'gates, including the output gate\'s inputs; NOT gates are not counted). '
                                'Checked before gates are assigned, so it also makes generation faster '
                                '(default: no limit)')
    gc_parser.add_argument('--max-extra-edges', type=int, default=None,
                           help='Leave out circuits with more than this many edges beyond two per gate: 0 '
                                'allows only 2-input gates, 1 allows one 3-input gate, and so on. Unlike '
                                '--max-edges, the same value suits circuits of every size. Few circuits with '
                                'many extra edges pass the filters, and they take most of the generation time '
                                '(default: no limit)')
    gc_parser.add_argument('--min-fan-in', type=int, default=None, help='Minimum number of inputs for each gate (default: 2)')
    gc_parser.add_argument('--max-fan-in', type=int, default=None, help='Maximum number of inputs for each gate (default: 6)')
    gc_parser.add_argument('--min-fan-out', type=int, default=None, help='Minimum number of outputs for each gate (default: 1)')
    gc_parser.add_argument('--max-fan-out', type=int, default=None, help='Maximum number of outputs for each gate (default: 5)')
    gc_parser.add_argument('--gate-assignment', type=str, default=None, choices=['random', 'all', 'and-only'], help='Gate assignment method: random or all (default: random)')
    gc_parser.add_argument('--not-gates', type=str, default=None, choices=['none', 'random', 'all'],
                            help='NOT gates on edges leaving the inputs: none, random (randomly insert them), '
                                 'or all (every reduced NOT pattern for each gate assignment; patterns that only '
                                 'swap an input for its complement are skipped) (default: none)')
    gc_parser.add_argument('--output-connections', type=str, default=None, choices=['sinks', 'any'],
                            help='How the output gate is connected: sinks (only to the nodes that feed nothing '
                                 'else, so the output never reads a signal that also feeds another gate) or any '
                                 '(those plus every subset of the other nodes, covering every single-output '
                                 'circuit; many more circuits) (default: sinks)')
    gc_parser.add_argument('--reject-redundant-inputs', action=argparse.BooleanOptionalAction, default=None,
                            help='Also reject circuits where some gate input can be removed without changing '
                                 'the output (circuit_filters.no_redundant_gate_inputs). Stricter than the '
                                 'default filters; meant for use with --output-connections any. Requires '
                                 '--gate-assignment all (default: False)')
    gc_parser.add_argument('--show-graphs', action=argparse.BooleanOptionalAction, default=None, help='Show generated graphs (default: False)')
    gc_parser.add_argument('--generate-image', action=argparse.BooleanOptionalAction, default=None, help='Write a PNG image for each generated circuit (default: True)')
    gc_parser.add_argument('--output-dir', type=str, default=None, help='Directory to save generated graphs and expressions (default: temp_out)')
    gc_parser.add_argument('--nauty-dir', type=str, default=None, help='Path to directory containing nauty binaries. Defaults to $NAUTY env var, then PATH (geng/directg or nauty-geng/nauty-directg)')
    gc_parser.add_argument('--if-exists', type=str, default=None, choices=['insert', 'overwrite'],
                            help='What to do if db_name already exists: (i)nsert into it or (o)verwrite it. '
                                 'If not given, you will be prompted interactively.')
    gc_parser.add_argument('--dry-run', action=argparse.BooleanOptionalAction, default=None,
                            help='Run generation without writing to the database. The database file is '
                                 'never created, opened, or modified (default: False)')
    gc_parser.add_argument('--workers', type=int, default=None, metavar='N',
                            help='Number of processes that assign gates and NOT gates and run the circuit '
                                 'filters (nearly all of the work). 0 means one per CPU. The database, its '
                                 'order, and the filter stats are the same for any number of workers '
                                 '(default: 1)')
    gc_parser.add_argument('--status-interval', type=float, default=None,
                            help='Seconds between progress updates (default: 10)')
    gc_parser.set_defaults(func=cmd_generate_circuits)

    layout_parser = subparsers.add_parser('layout', help='Render a circuit from a .pkl file')
    layout_parser.add_argument('pkl_file', help='Path to the .pkl file containing the circuit graph')
    layout_parser.set_defaults(func=cmd_layout)

    view_circuits_parser = subparsers.add_parser('view-circuits', help='Render every circuit in a database, one at a time')
    view_circuits_parser.add_argument('db_name', nargs='?', default=None,
                                       help='Path to the sqlite database of circuits; "@name.sqlite" names a '
                                            'database in rysy_dl\'s own folder or in RYSY_DL_DB_DIR (default '
                                            '~/.rysy_dl/db). Defaults to the database packaged with rysy_dl.')
    view_circuits_parser.add_argument('--id', type=int, default=None,
                                       help='Only display the circuit with this id, instead of stepping through '
                                            'the whole database. The id is shown in the title of each circuit '
                                            'as it is displayed.')
    for name, description in VIEW_CIRCUITS_FILTERS.items():
        view_circuits_parser.add_argument(f"--{name.replace('_', '-')}", type=_int_or_range, default=None,
                                           metavar='N|MIN-MAX',
                                           help=f'Only display circuits whose {description} is N, '
                                                f'or between MIN and MAX inclusive.')
    view_circuits_parser.set_defaults(func=cmd_view_circuits)

    select_parser = subparsers.add_parser(
        'select-circuits',
        help='Build a database of the circuits in another database that pass a set of filters '
             '(e.g. a small database for one PrairieLearn question)')
    select_parser.add_argument('db_name',
                               help='Path to the sqlite database to write; "@name.sqlite" puts a new database in '
                                    'RYSY_DL_DB_DIR (default ~/.rysy_dl/db). If it already exists, you will be '
                                    'prompted to insert into it, overwrite it, or quit (see --if-exists).')
    select_parser.add_argument('--source', default=None, metavar='DB',
                               help='Path to the sqlite database to select circuits from; "@name.sqlite" names '
                                    'a database in rysy_dl\'s own folder or in RYSY_DL_DB_DIR (default '
                                    '~/.rysy_dl/db). It is never modified. Defaults to the database packaged '
                                    'with rysy_dl.')
    for name, description in VIEW_CIRCUITS_FILTERS.items():
        select_parser.add_argument(f"--{name.replace('_', '-')}", type=_int_or_range, default=None,
                                   metavar='N|MIN-MAX',
                                   help=f'Only select circuits whose {description} is N, '
                                        f'or between MIN and MAX inclusive.')
    select_parser.add_argument('--netlist-filter', type=_netlist_filter, action='append', default=None,
                               metavar='NAME',
                               help='Only select circuits that pass this function from circuit_filters. May '
                                    'be given more than once; a circuit must pass every one. One of: '
                                    + ', '.join(sorted(NETLIST_FILTERS)))
    select_parser.add_argument('--max-circuits', type=_positive_int, default=None, metavar='N',
                               help='Add at most N circuits, chosen at random from those that pass every '
                                    'filter (default: every circuit that passes)')
    select_parser.add_argument('--seed', type=int, default=None,
                               help='Seed for choosing circuits with --max-circuits; the same seed, source, '
                                    'and filters always choose the same circuits. If not given, one is chosen '
                                    'at random and reported.')
    select_parser.add_argument('--if-exists', type=str, default=None, choices=['insert', 'overwrite'],
                               help='What to do if db_name already exists: insert into it (keeping the '
                                    'circuits already there) or overwrite it. If not given, you will be '
                                    'prompted interactively.')
    select_parser.set_defaults(func=cmd_select_circuits)

    info_parser = subparsers.add_parser(
        'db-info', help='Show what circuit databases hold and how they were built')
    info_parser.add_argument('db_names', nargs='*', metavar='db_name',
                             help='Path to a circuit database; "@name.sqlite" names a database in '
                                  'rysy_dl\'s own folder or in RYSY_DL_DB_DIR (default ~/.rysy_dl/db). '
                                  'Defaults to the database packaged with rysy_dl.')
    info_parser.set_defaults(func=cmd_db_info)

    upgrade_parser = subparsers.add_parser('upgrade-db', help='Update circuit databases to the current schema, in place')
    upgrade_parser.add_argument('db_names', nargs='+', metavar='db_name',
                                 help='Path to a sqlite database of circuits. Databases that are already '
                                      'current are left unchanged.')
    upgrade_parser.set_defaults(func=cmd_upgrade_db)

    dbs_parser = subparsers.add_parser(
        'generate-dbs',
        help='Build databases from recipes: the standard large databases, or your own',
        description='Build each named database from its recipe, a generate-circuits config file named '
                    'after it: NAME.cfg builds @NAME.sqlite, which goes in RYSY_DL_DB_DIR (default '
                    '~/.rysy_dl/db). Standard recipes ship with rysy_dl; put your own recipes in the '
                    'same folder as your databases.')
    dbs_parser.add_argument('names', nargs='*', metavar='NAME',
                            help='Databases to build, e.g. circuit_templates_n3-9 (or @circuit_templates_n3-9.sqlite)')
    dbs_parser.add_argument('--all', action='store_true',
                            help='Build every standard database (not your own, and not the ones that ship with '
                                 'rysy_dl)')
    dbs_parser.add_argument('--list', action='store_true',
                            help='List the recipes and whether each database has been built')
    dbs_parser.add_argument('--show', metavar='NAME', default=None,
                            help='Print a recipe, e.g. to copy as a starting point for your own')
    dbs_parser.add_argument('--workers', type=int, default=0, metavar='N',
                            help='Processes to use, as for generate-circuits (default: 0, one per CPU)')
    dbs_parser.add_argument('--if-exists', default=None, choices=['insert', 'overwrite'],
                            help='What to do if a database already exists. If not given, you will be prompted.')
    dbs_parser.add_argument('--nauty-dir', default=None,
                            help='Directory with the nauty programs, as for generate-circuits')
    dbs_parser.set_defaults(func=cmd_generate_dbs)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=LOG_LEVELS[args.log_level])
    args.func(args)


if __name__ == '__main__':
    main()
