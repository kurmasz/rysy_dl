"""
circuit_layout.py

Lay out a combinational netlist as a schemdraw Drawing.

The netlist is a networkx DiGraph in which every node has a 'gate' attribute:
'src' for an input, otherwise a key of GATE_CLASSES. Edges run from each node
to the gates it feeds, and exactly one node -- the output -- feeds nothing.

This module is the entry point; the work is done by the phases in
`rysy_dl.layout`, which see for how the layout is arrived at.

:copyright: 2026 Zachary Kurmas and Andrew Kurmas
"""

import base64
import io
import pathlib
from collections import Counter

import schemdraw

from .layout import (global_placement, layering, ordering, placement, refinement,
                     render, routing)
from .layout.gates import GATE_CLASSES  # noqa: F401  (part of this module's interface)
from .layout.state import LayoutState, SpacingConfig


def assign_source_labels(graph, name_list=None, source_order=None):
    """Set each source node's 'label' attribute, in order, from `name_list`.

    :param graph: the netlist whose source nodes (in-degree 0) are labeled in place.
    :param name_list: the labels to hand out; defaults to 'a' through 'h'. Extra names are ignored.
    :param source_order: the order in which the sources receive labels: None for sorted node ids,
                         'top_to_bottom' for the order they appear in the netlist's layout, or a
                         list containing each source node exactly once.
    :raises ValueError: if `source_order` is any other string, or a list that leaves out a source,
                        repeats one, or contains anything else. No labels are changed.

    If the labels are not in node-id order, pass `variable_order` to circuit_analyzer's
    generate_truth_table and evaluate_circuit to say which input is which column or bit.
    """
    if name_list is None:
        name_list = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h']
    sources = [node for node in graph.nodes() if graph.in_degree(node) == 0]
    if source_order is None:
        source_order = sorted(sources)
    elif source_order == 'top_to_bottom':
        source_order = sources_top_to_bottom(graph)
    elif isinstance(source_order, str):
        raise ValueError(f"Unknown source order: {source_order!r}")
    else:
        source_order = list(source_order)
        if Counter(source_order) != Counter(sources):
            raise ValueError(f"source_order must contain each source node exactly once: "
                             f"got {source_order}, but the sources are {sources}")
    for i, node in enumerate(source_order):
        graph.nodes[node]['label'] = name_list[i]


def sources_top_to_bottom(netlist):
    """Return the netlist's source nodes in the order they appear in its layout,
    top to bottom.

    Labels don't affect the layout's geometry, so this can be called before the
    sources are labeled, and its result passed to `assign_source_labels`.
    """
    state = compute_layout(netlist)
    return sorted(state.sources, key=lambda node: -state.y[node])


# How node heights are chosen. Each method suits some circuits better than the
# other -- 'layered' tends to give fewer crossings, 'global' fewer bends -- and
# both are quick, so the default is to try both and keep the better result.
PLACEMENT_METHODS = {
    'layered': placement.place_nodes,           # one layer at a time, outward from the sink
    'global': global_placement.place_nodes,     # all heights at once
}
PLACEMENT = 'best'


def _place_nodes(state, method):
    """Set state.y by `method`: one of PLACEMENT_METHODS, or 'best' for
    whichever of them comes out best (see `refinement.quality`) once refined."""
    if method != 'best' and method not in PLACEMENT_METHODS:
        raise ValueError(f"Unknown placement method: {method!r}")
    methods = PLACEMENT_METHODS.values() if method == 'best' else [PLACEMENT_METHODS[method]]

    best = None
    for place_nodes in methods:
        place_nodes(state)
        refinement.refine(state)
        result = (refinement.quality(state), dict(state.y))
        if best is None or result[0] < best[0]:
            best = result
    state.y = best[1]


def compute_layout(netlist, spacing=None, placement_method=None):
    """Work out where everything goes -- nodes, wires and junction dots -- and
    return it as a LayoutState, without drawing anything.

    `spacing` overrides the default SpacingConfig, and `placement_method` the
    module-level PLACEMENT.
    """
    state = LayoutState(netlist=netlist, spacing=spacing or SpacingConfig())

    layering.assign_layers(state)
    layering.insert_dummies(state)

    ordering.order_layers(state)
    ordering.assign_pins(state)

    placement.set_layer_positions(state)
    _place_nodes(state, placement_method or PLACEMENT)

    routing.route(state)
    return state


def build_layout(netlist, spacing=None, placement_method=None):
    """Compute the layout and draw it, returning the whole LayoutState. The
    Drawing is `state.diagram`; callers that want only that should use
    `layout_circuit`."""
    state = compute_layout(netlist, spacing, placement_method)
    render.draw(state)
    return state


def layout_circuit(netlist):
    """Return a schemdraw Drawing of `netlist`.

    The output pin of the circuit's output gate is at (0, 0) and everything
    else is drawn to its left, so most x-coordinates are negative.
    """
    return build_layout(netlist).diagram


def layout_circuit_png(netlist):
    schemdraw.use('matplotlib')
    circuit_diagram = layout_circuit(netlist)
    return io.BytesIO(circuit_diagram.get_imagedata(fmt='png'))


def save_circuit_diagram(netlist, path):
    """Save a drawing of `netlist` to the file `path`, replacing any file already there.

    The extension of `path` chooses the format: .png, .svg, .pdf, .jpg, or any other that matplotlib
    can write. Prefer .png for screens and .svg or .pdf for print; JPEG tends to blur sharp lines.

    :raises ValueError: if the extension is missing or isn't a supported format. No file is written.
    """
    path = pathlib.Path(path)
    schemdraw.use('matplotlib')
    image = layout_circuit(netlist).get_imagedata(fmt=path.suffix.lstrip('.').lower())
    path.write_bytes(image)


def layout_circuit_image_url(netlist):
    """Return a PNG drawing of `netlist` as a `data:` URL: a string that contains the whole image and
    can be used directly as the `src` of an HTML <img>."""
    png = layout_circuit_png(netlist).getvalue()
    return 'data:image/png;base64,' + base64.b64encode(png).decode('ascii')
