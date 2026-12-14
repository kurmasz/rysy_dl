"""
layout_metrics.py

Score the quality of the layouts produced by `circuit_layout` over a corpus of
circuits, so changes to the layout algorithm can be evaluated by measurement
instead of by eye.

Every metric here is "lower is better".

    crossings     Places where two wires visibly cross. Measured on the wire
                  segments of the finished layout -- stub, vertical channel, and
                  horizontal run -- not on an idealised straight line between
                  layers, because which wires cross depends on the vertical
                  channel each one is routed through, and channel assignment
                  is part of what a layout change might alter. Wires that meet
                  at a T-junction are connections, not crossings, and aren't
                  counted.

    jogs          Total direction changes over all wires, measured between the
                  real endpoints: the output pin a wire leaves from and the
                  specific input pin it lands on. Measuring node-to-node
                  instead misses the most common jog of all -- several sources
                  running into one gate, where the sources are stacked at a
                  different pitch than the gate's input pins, so every wire
                  steps a little on the way in.

                  No allowance is subtracted for jogs that look unavoidable. A
                  source's height is free (it is only a label), so a wire into
                  one can always in principle be straightened; deciding which
                  of the rest are truly forced needs the whole layout, not one
                  wire, so this counts them all and leaves the judgement to
                  whoever reads the comparison.

    straight_wire_pct
                  Percentage of wires drawn as a single straight line, pin to
                  pin. Higher is better. The most legible thing a wire can be.

    collisions    Pairs of parallel wires running along the same track closely
                  enough to read as one line. A perpendicular crossing is at
                  least unambiguous -- you can still see which wire is which --
                  but two wires sharing a track are genuinely misleading, so
                  these matter more than crossings, not less. The segments of a
                  single wire meet end to end rather than overlapping, so a
                  wire is never counted against itself.

    crowded_junctions
                  Junction dots sitting close to a wire crossing. A dot means
                  "these wires connect" and a crossing means "these wires do
                  not"; put them within a few pixels of each other and the
                  reader cannot tell which is which, so the diagram stops
                  saying what it means.

    wire_length   Total length of the drawn wire segments.
    area          Bounding-box width * height of the placed nodes.

Typical use -- record a baseline, change the algorithm, then compare against it
(the same --seed and --limit must be used for both, or the two runs aren't
scoring the same circuits)::

    python -m rysy_dl.layout_metrics --db temp_out/circuits3.db --out baseline.json
    ...edit circuit_layout.py...
    python -m rysy_dl.layout_metrics --db temp_out/circuits3.db --compare baseline.json

:copyright: 2026 Zachary Kurmas and Andrew Kurmas
"""

import argparse
import json
import random
import statistics
import sys

import schemdraw

from .circuit_layout import assign_source_labels, compute_layout
from .circuit_database import CircuitDatabase
from .layout.refinement import path_heights, wire_paths

# Positions are in drawing units of order 1, so anything below this is
# floating-point noise rather than a real gap, bend, or overlap.
EPS = 1e-6

# Per-circuit fields that get averaged across the corpus, in report order.
# Two parallel wires closer than this read as a single line at normal size.
COLLISION_CLEARANCE = 0.1

# A junction dot nearer than this to a crossing is hard to tell apart from it.
JUNCTION_CLEARANCE = 0.3

REPORTED = (
    'collisions',
    'crowded_junctions',
    'crossings',
    'jogs',
    'worst_wire_jogs',
    'wire_length',
    'area',
    'height',
    'width',
)

# Reported alongside REPORTED, but these are percentages where higher is better.
HIGHER_IS_BETTER = ('straight_wire_pct', 'collision_free_pct', 'crossing_free_pct')


def drawn_segments(state):
    """The wire segments of the layout, as ((x1, y1), (x2, y2)) pairs."""
    return [(wire.start, wire.end) for wire in state.wires]


def count_crossings(segments):
    """Count places where a horizontal wire crosses through a vertical one.

    The routing is orthogonal, so every crossing is one horizontal segment
    meeting one vertical segment. The comparison is strict at both ends: a
    wire that *terminates* on another (a T-junction, i.e. a real electrical
    connection, drawn with a dot) touches at an endpoint rather than passing
    through, and is correctly not counted.
    """
    horizontals, verticals = [], []
    for (x1, y1), (x2, y2) in segments:
        if abs(y1 - y2) <= EPS and abs(x1 - x2) > EPS:
            horizontals.append((y1, min(x1, x2), max(x1, x2)))
        elif abs(x1 - x2) <= EPS and abs(y1 - y2) > EPS:
            verticals.append((x1, min(y1, y2), max(y1, y2)))

    crossings = 0
    for y, x_low, x_high in horizontals:
        for x, y_low, y_high in verticals:
            if x_low + EPS < x < x_high - EPS and y_low + EPS < y < y_high - EPS:
                crossings += 1
    return crossings


def count_collisions(segments, clearance=COLLISION_CLEARANCE):
    """Count pairs of parallel wires sharing a track (see module docstring).

    Two segments collide when they run in the same direction, their extents
    genuinely overlap rather than merely touching end to end, and their tracks
    are nearer than `clearance`.
    """
    horizontals, verticals = [], []
    for (x1, y1), (x2, y2) in segments:
        if abs(y1 - y2) <= EPS and abs(x1 - x2) > EPS:
            horizontals.append((y1, min(x1, x2), max(x1, x2)))
        elif abs(x1 - x2) <= EPS and abs(y1 - y2) > EPS:
            verticals.append((x1, min(y1, y2), max(y1, y2)))

    total = 0
    for group in (horizontals, verticals):
        for i in range(len(group)):
            track_i, low_i, high_i = group[i]
            for j in range(i + 1, len(group)):
                track_j, low_j, high_j = group[j]
                # `clearance - EPS`, not `clearance`: a wire deliberately placed
                # exactly one clearance away lands a float-ulp short of it.
                if (abs(track_i - track_j) < clearance - EPS
                        and min(high_i, high_j) - max(low_i, low_j) > EPS):
                    total += 1
    return total


def junction_points(state):
    """Where the layout puts a junction dot -- a real electrical connection."""
    return list(state.dots)


def crossing_points(segments):
    """Where a horizontal wire passes through a vertical one (see count_crossings)."""
    horizontals, verticals = [], []
    for (x1, y1), (x2, y2) in segments:
        if abs(y1 - y2) <= EPS and abs(x1 - x2) > EPS:
            horizontals.append((y1, min(x1, x2), max(x1, x2)))
        elif abs(x1 - x2) <= EPS and abs(y1 - y2) > EPS:
            verticals.append((x1, min(y1, y2), max(y1, y2)))

    points = []
    for y, x_low, x_high in horizontals:
        for x, y_low, y_high in verticals:
            if x_low + EPS < x < x_high - EPS and y_low + EPS < y < y_high - EPS:
                points.append((x, y))
    return points


def count_crowded_junctions(state, segments, clearance=JUNCTION_CLEARANCE):
    """Count junction dots sitting within `clearance` of a crossing."""
    crossings = crossing_points(segments)
    total = 0
    for dot_x, dot_y in junction_points(state):
        for cross_x, cross_y in crossings:
            if (dot_x - cross_x) ** 2 + (dot_y - cross_y) ** 2 < clearance ** 2:
                total += 1
    return total


def count_jogs(state):
    """Return (total jogs, worst single wire, percent of wires drawn straight).

    Heights are taken at the real pins at each end -- the output pin a wire
    leaves from and the input pin it lands on -- and at each dummy waypoint in
    between.
    """
    total = worst = straight = wires = 0
    for path in wire_paths(state.netlist):
        heights = path_heights(state, path)
        jogs = sum(1 for a, b in zip(heights, heights[1:]) if abs(a - b) > EPS)
        total += jogs
        worst = max(worst, jogs)
        wires += 1
        if jogs == 0:
            straight += 1

    return total, worst, (100.0 * straight / wires if wires else 0.0)


def layout_metrics(netlist):
    """Lay out `netlist` and return a dict of quality metrics (see module docstring)."""
    return metrics_from_state(compute_layout(netlist))


def metrics_from_state(state):
    """Quality metrics for a LayoutState from `compute_layout` or `build_layout`."""
    segments = drawn_segments(state)
    jogs, worst, straight_pct = count_jogs(state)

    wire_length = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in segments)
    xs = [state.x(node) for node in state.y]
    ys = list(state.y.values())
    width = max(xs) - min(xs)
    height = max(ys) - min(ys)

    return {
        'collisions': count_collisions(segments),
        'crowded_junctions': count_crowded_junctions(state, segments),
        'crossings': count_crossings(segments),
        'jogs': jogs,
        'worst_wire_jogs': worst,
        'straight_wire_pct': straight_pct,
        'wire_length': wire_length,
        'area': width * height,
        'height': height,
        'width': width,
    }


def sample_circuits(db_path, limit, seed):
    """Yield (circuit_id, graph) for a deterministic sample of the database.

    Ids are sampled rather than rows so that a huge database isn't pulled into
    memory just to throw most of it away; the same (limit, seed) always selects
    the same circuits, which is what makes two runs comparable.
    """
    with CircuitDatabase(db_path, read_only=True) as db:
        ids = [row['id'] for row in db._open_conn().execute("SELECT id FROM circuits ORDER BY id")]
        if limit and limit < len(ids):
            ids = sorted(random.Random(seed).sample(ids, limit))

        for circuit_id in ids:
            graph = db.get_entry(circuit_id)['netlist']
            if not any('label' in attrs for _, attrs in graph.nodes(data=True)):
                assign_source_labels(graph)
            yield circuit_id, graph


def score_corpus(db_path, limit, seed):
    """Lay out a sample of the corpus and return (aggregate dict, failures list)."""
    per_circuit = []
    failures = []
    for circuit_id, graph in sample_circuits(db_path, limit, seed):
        try:
            per_circuit.append(layout_metrics(graph))
        except Exception as exc:  # a layout that raises is itself a result worth reporting
            failures.append({'id': circuit_id, 'error': repr(exc)})

    if not per_circuit:
        raise SystemExit("No circuits could be laid out; nothing to report.")

    aggregate = {field: statistics.mean(m[field] for m in per_circuit) for field in REPORTED}
    aggregate['straight_wire_pct'] = statistics.mean(m['straight_wire_pct'] for m in per_circuit)
    aggregate['collision_free_pct'] = (
        100.0 * sum(1 for m in per_circuit if m['collisions'] == 0) / len(per_circuit))
    aggregate['crossing_free_pct'] = (
        100.0 * sum(1 for m in per_circuit if m['crossings'] == 0) / len(per_circuit))
    aggregate['circuits'] = len(per_circuit)
    aggregate['failures'] = len(failures)
    return aggregate, failures


def _format_row(label, value, baseline=None, higher_is_better=False):
    if baseline is None:
        return f"  {label:<20} {value:>12.4f}"
    delta = value - baseline
    if abs(baseline) > EPS:
        change = f"{delta:+.4f} ({100.0 * delta / abs(baseline):+.1f}%)"
    else:
        change = f"{delta:+.4f}"
    if abs(delta) <= EPS:
        marker = ''
    else:
        better = (delta > 0) if higher_is_better else (delta < 0)
        marker = '  better' if better else '  WORSE'
    return f"  {label:<20} {value:>12.4f}   was {baseline:>10.4f}   {change}{marker}"


def report(aggregate, failures, baseline=None):
    print(f"circuits scored: {aggregate['circuits']}   failures: {aggregate['failures']}")
    print()
    for field in REPORTED:
        print(_format_row(field, aggregate[field], baseline.get(field) if baseline else None))
    for field in HIGHER_IS_BETTER:
        print(_format_row(field, aggregate[field],
                          baseline.get(field) if baseline else None,
                          higher_is_better=True))

    if failures:
        print(f"\n{len(failures)} failure(s); first few:")
        for failure in failures[:5]:
            print(f"  id={failure['id']}: {failure['error']}")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Score circuit_layout's output over a corpus of circuits.")
    parser.add_argument('--db', default=None,
                        help="Circuit database to sample (default: the packaged database). "
                             "A '@name' path names a database in rysy_dl's own folder or in "
                             "RYSY_DL_DB_DIR (default ~/.rysy_dl/db).")
    parser.add_argument('--limit', type=int, default=300,
                        help="Number of circuits to score; 0 scores the whole database (default: 300).")
    parser.add_argument('--seed', type=int, default=20260820,
                        help="Seed for choosing which circuits to sample (default: 20260820). "
                             "Two runs must share --seed and --limit to be comparable.")
    parser.add_argument('--out', default=None, help="Write the aggregate scores to this JSON file.")
    parser.add_argument('--compare', default=None,
                        help="Read a JSON file written by --out and show the change against it.")
    args = parser.parse_args(argv)

    schemdraw.use('matplotlib')
    aggregate, failures = score_corpus(args.db, args.limit, args.seed)

    baseline = None
    if args.compare:
        with open(args.compare) as handle:
            baseline = json.load(handle)
        if baseline.get('circuits') != aggregate['circuits']:
            print(f"WARNING: baseline scored {baseline.get('circuits')} circuits, "
                  f"this run scored {aggregate['circuits']}; "
                  f"re-run with matching --limit/--seed for a meaningful comparison.\n",
                  file=sys.stderr)

    report(aggregate, failures, baseline)

    if args.out:
        with open(args.out, 'w') as handle:
            json.dump(aggregate, handle, indent=2, sort_keys=True)
        print(f"\nwrote {args.out}")

    return 0


if __name__ == '__main__':
    raise SystemExit(main())
