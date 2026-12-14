#!/usr/bin/env bash
set -euo pipefail

# Build the larger standard databases, which are too big to ship with rysy_dl. Each is built from
# its recipe in src/rysy_dl/db/recipes by `rysy_dl generate-dbs`, which works for anyone who has
# installed rysy_dl (this script is just a shortcut in a source checkout). The databases go in
# RYSY_DL_DB_DIR (default ~/.rysy_dl/db), or replace copies already in src/rysy_dl/db.
# `rysy_dl generate-dbs --list` shows every recipe.

rysy_dl generate-dbs circuit_templates_n3-9 concrete_circuits_3in5g_e13_n8-8 "$@"
