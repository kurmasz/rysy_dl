#!/usr/bin/env bash
set -euo pipefail

# Rebuild the databases that ship with rysy_dl, in a source checkout. Each is built from its recipe
# in src/rysy_dl/db/recipes (a generate-circuits config file), which says what it holds and why.
# Like generate-circuits, this prompts if a database already exists (insert, overwrite, or quit;
# quitting stops this script). --workers 0 uses every CPU; the result is the same as with one worker.

# Locate the database directory relative to this script, so it works from any working directory.
DB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../src/rysy_dl/db" && pwd)"

for name in builtin_circuit_templates_n3-8 builtin_concrete_circuits_n4-8; do
    rysy_dl generate-circuits --config "$DB_DIR/recipes/$name.cfg" --workers 0 "$DB_DIR/$name.sqlite"
done
