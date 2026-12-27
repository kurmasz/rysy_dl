# STOP HERE



## Terms
  * _graph_ / _digraph_: The raw directed acyclic graph (DAG) that underlies a circuit. No gates have been assigned to nodes.
  * _netlist_: A `networkx` graph object with sources and gates assigned to nodes.
  * _circuit_: An instance of the `Circuit` class. The `Circuit` class is a "thin" class that 
    delegates to functions in various circuit-related modules. Tools like PrairieLearn will primarily interact
    with `Circuit` objects.


`rysy_dl` supports both offline and online question generation.

_Offline_ question generation means generating questions ahead of time --- for example, preparing a pencil-and-paper exams. Offline generation algorithms typically run on personal machines, or in other environments where there are not tight time and space limits. In such environments instructors can maintain a somewhat large (100s of MB) database and generate questions by randomly choosing a circuit from the database that passes a set of filters. Because this process is run offline, it is reasonable to randomly select circuits from the database until one that meets the criteria
set for the problem being generated.

_Online_ question generation is when an online assessment platform, such as PrairieLearn, runs code 
to generate questions on the fly when a student begins an assessment. The challenge in this case is to make sure that (a) the database 
is small enough to be acceptable to the assessment platform [^db-and-pl], and 
(b) the percentage of circuits that pass the filters is large enough that selecting an acceptable circuit can be done quickly (e.g., does not require too many repeated draws).

`rysy_dl` address these online generation challenges by running the filters offline to produce a fixed database of circuits for each question.
Each entry in the database is about 100 bytes, so a database of 10,000 circuits is only about 1MB. Storing 1MB for each of a dozen or so questions meets PrairieLearn's expected resource usage whereas uploading a single multi-GB database does not. In addition, these pre-generated, per-question databases contain only desirable circuits, so there is no need for further filtering at run time and only minimal need for additional  processing.