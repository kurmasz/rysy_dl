# STOP HERE



## Terms
  * _graph_ / _digraph_: The raw directed acyclic graph (DAG) that underlies a circuit. No gates have been assigned to nodes.
  * _netlist_: A `networkx` graph object with sources and gates assigned to nodes.
  * _circuit_: An instance of the `Circuit` class. The `Circuit` class is a "thin" class that 
    delegates to functions in various circuit-related modules. Tools like PrairieLearn will primarily interact
    with `Circuit` objects.
