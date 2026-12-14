# Circuit Generation

At a high level, our approach to circuit generation is to 
  1. (Conceptually) enumerate all possible circuits, then
  2. Apply filters to remove circuits that do not make for good combinational circuit exercises.

Example filters remove circuits with:
   * excessively large fan-in or fan-out
   * too little variety in gates (e.g., a circuit comprising only AND gates)
   * unrealistic patterns (e.g., an AND gate with both `X` and `X'` as inputs)


## High-Level Enumeration Workflow

At a high-level, our conceptual workflow is as follows:
  1. Use an external tool called [`nauty`](https://pallini.di.uniroma1.it/) to enumerate all directed acyclic graphs (DAGs) on `n` nodes.
  2. Enumerate all possible gate assignments to each DAG

## Pruning

The high-level workflow described above is inefficient. First, many
DAGs will not produce suitable circuits. Before we even bother assigning gates 
to a DAG, we must verify that 
  * The DAG has a reasonable number of sources and exactly one sink.
  * None of the internal nodes have too many incoming or outgoing arcs.