# Drawing circuits with PrairieLearn's `file()`

**Most questions don't need this.** To show a circuit, call `circuit.to_image_url()` in `generate()`
(see [questions.md](questions.md#showing-the-circuit)). This page describes the other way, in which
PrairieLearn asks the question for the image each time a browser requests it.

## When to use it

`to_image_url()` stores the whole image (roughly 20 KB) in `data["params"]`, which PrairieLearn saves
with the variant and passes to the question's code each time the question is displayed or graded. That
suits a few small diagrams. Use `file()` instead when the image

* depends on the student's answer, which doesn't exist yet when `generate()` runs (for example, a
  drawing of the expression the student submitted);
* is large, or is one of many;
* should be downloadable (`pl-file-download`) or shown with an element that takes a file name
  (`pl-figure`); or
* is rarely looked at, so that drawing it for every variant would be wasteful.

## How it works

`file()` runs separately from `generate()`, so it can't use the `Circuit` that `generate()` created. It
sees only what was saved in `data`, which must be JSON. So `generate()` saves the circuit with
`to_json_safe()`, and `file()` rebuilds it with `Circuit.from_json_safe()` and draws it. The JSON is
small (well under 1 KB) and includes the labels on the inputs.

In `server.py`:

```python
import rysy_dl


def generate(data):
    with rysy_dl.CircuitDatabase("quiz.sqlite", read_only=True) as db:
        circuit = db.get_random_circuit(num_inputs=None)
    data["params"]["circuit1"] = circuit.to_json_safe()


def file(data):
    if data["filename"] == "circuit1.png":
        return rysy_dl.Circuit.from_json_safe(data["params"]["circuit1"]).layout_png()
```

In `question.html`:

```html
<pl-figure file-name="circuit1.png" type="dynamic"></pl-figure>
```

`type="dynamic"` is what makes PrairieLearn call `file()`; the name requested is in
`data["filename"]`. To write the `<img>` yourself (for example, to give it a style or an event
handler), use PrairieLearn's URL for dynamic files:

```html
<img src="{{options.client_files_question_dynamic_url}}/circuit1.png" alt="Circuit diagram">
```

Set the labels in `generate()`, before calling `to_json_safe()`. The image is drawn from the JSON when
it is requested, so if a later version of `rysy_dl` lays circuits out differently, existing variants are
redrawn with the new layout. Labels assigned with `source_order='top_to_bottom'` are not reassigned, so
they may then no longer run from top to bottom.

## Sharing one `file()` among questions: `circuit_file()`

If several questions in a course need this, put the function in the course's `serverFilesCourse`. This is
`circuit_file()` from `serverFilesCourse/template_code/shared.py` in GVSU's CIS 351 course:

```python
import re
import rysy_dl

def circuit_file(data):
    stem = data['filename'].rsplit('.', 1)[0]
    index = re.search(r'\d+$', stem).group()
    circuit = rysy_dl.Circuit.from_json_safe(data["params"][f'circuit{index}'])
    return circuit.layout_png()
```

A question uses it like this:

```python
import template_code.shared


def file(data):
    return template_code.shared.circuit_file(data)
```

The number at the end of the file name says which circuit to draw, so a question can show more than one:

| `file-name` in `question.html` | Circuit drawn |
|---|---|
| `circuit1.png` | `data["params"]["circuit1"]` |
| `circuit2.png` | `data["params"]["circuit2"]` |
| `figure2.png` | `data["params"]["circuit2"]` (only the number matters) |

The names must follow that pattern: a file name with no number before the extension, or whose number has
no matching parameter, raises an exception. The image is always a PNG, whatever the extension.

`circuit_file()` is not part of `rysy_dl` because it depends on PrairieLearn's `data` dictionary and on
this naming convention. `rysy_dl` itself deals only with circuits, expressions, and strings.
