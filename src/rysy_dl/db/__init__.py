"""
db subpackage

Houses rysy_dl's packaged default circuit database. Living inside the package
(rather than as a sibling of src/) means it's covered by the existing PrairieLearn
bind-mount of src/rysy_dl and by any future pip/PyPI package-data declaration,
with no extra wiring needed in either case.

Also decides where '@name.sqlite' database names point: see `resolve_db_path`.
"""

import os
from pathlib import Path

DB_DIR = Path(__file__).parent
# DEFAULT_DB_PATH = DB_DIR / 'builtin_circuit_templates_n3-8.sqlite'
DEFAULT_DB_PATH = DB_DIR / 'builtin_concrete_circuits_n4-8.sqlite'
# DEFAULT_DB_PATH = DB_DIR / 'concrete_circuits_3in5g_e13_n8-8_gatemix.sqlite'

# Names the folder that holds the user's own databases (see `user_db_dir`).
DB_DIR_ENV_VAR = 'RYSY_DL_DB_DIR'

# Every database that ships with rysy_dl has a name starting with this, and no other '@' database
# may: so a user's database can never be shadowed by one that ships, now or in a later release.
BUILTIN_PREFIX = 'builtin_'


def user_db_dir():
    """
    The folder for the user's own '@' databases: the one named by the RYSY_DL_DB_DIR environment
    variable (``~`` is expanded), or ``~/.rysy_dl/db`` if that isn't set. Read on every call, so a
    change to the variable takes effect at once. The folder needn't exist yet.
    """
    configured = os.environ.get(DB_DIR_ENV_VAR)
    if configured:
        return Path(configured).expanduser()
    return Path.home() / '.rysy_dl' / 'db'


def is_at_name(db_path):
    """True if `db_path` is an '@name' database name rather than a path."""
    return isinstance(db_path, str) and db_path.startswith('@')


def is_builtin_name(db_path):
    """True if `db_path` is an '@builtin_...' name: one reserved for the databases that ship with rysy_dl."""
    return is_at_name(db_path) and db_path[1:].startswith(BUILTIN_PREFIX)


def check_not_builtin(db_path):
    """
    Raise ValueError if `db_path` is an '@builtin_...' name. Called before creating or writing to a
    database, since only the databases that ship with rysy_dl may have such names.
    """
    if is_builtin_name(db_path):
        raise ValueError(
            f"{db_path}: names starting with '@{BUILTIN_PREFIX}' are reserved for the databases that "
            f"ship with rysy_dl; choose a name that doesn't start with '{BUILTIN_PREFIX}'")


def builtin_names():
    """The '@' names of the databases that ship with rysy_dl, sorted."""
    return sorted('@' + path.name for path in DB_DIR.glob(BUILTIN_PREFIX + '*.sqlite'))


def resolve_db_path(db_path):
    """
    Resolve a db_path argument, honoring the '@' prefix convention. A string of the form
    '@name.sqlite' names a database by name instead of by path, so code and scripts that use it
    work on any machine:

      1. A name starting with 'builtin_' (`BUILTIN_PREFIX`) is a database that ships with rysy_dl:
         always 'name.sqlite' in rysy_dl's own `DB_DIR`.
      2. Any other name is 'name.sqlite' in `DB_DIR` if that exists (in a source checkout, extra
         databases are often generated there), and otherwise 'name.sqlite' in `user_db_dir()`
         (RYSY_DL_DB_DIR, or ~/.rysy_dl/db), whether or not it exists yet: this is where a new
         '@' database is created.

    Users may not create '@builtin_' databases (see `check_not_builtin`), so a user's database is
    never shadowed by one that ships with rysy_dl.

    Anything else -- a plain string, a Path, or None -- is returned unchanged.

    :param db_path: The db_path value passed to `CircuitDatabase`, `create`, etc.
    :returns: The path to use (a Path for an '@' name; otherwise `db_path` itself).
    """
    if is_at_name(db_path):
        name = db_path[1:]
        packaged = DB_DIR / name
        if packaged.exists() or name.startswith(BUILTIN_PREFIX):
            return packaged
        return user_db_dir() / name
    return db_path


# Recipes: generate-circuits config files that say how to build a database, named after it
# ('NAME.cfg' builds '@NAME.sqlite'). The standard ones ship with rysy_dl; users may keep their own
# in their database folder. `rysy_dl generate-dbs NAME` builds one.
RECIPE_DIR = DB_DIR / 'recipes'
RECIPE_SUFFIX = '.cfg'


class RecipeError(ValueError):
    """A recipe can't be used: it doesn't exist, or its name is reserved or defined twice."""


def recipe_name(text):
    """The recipe name in `text`, which may also be written '@NAME.sqlite' or 'NAME.sqlite'."""
    name = text[1:] if text.startswith('@') else text
    return name[:-len('.sqlite')] if name.endswith('.sqlite') else name


def _recipes_in(folder):
    if not folder.is_dir():
        return {}
    return {path.name[:-len(RECIPE_SUFFIX)]: path for path in sorted(folder.glob('*' + RECIPE_SUFFIX))}


def standard_recipes():
    """The recipes that ship with rysy_dl, as {name: path}, including those of the '@builtin_' databases."""
    return _recipes_in(RECIPE_DIR)


def user_recipes():
    """The user's own recipes (the .cfg files in `user_db_dir()`), as {name: path}."""
    return _recipes_in(user_db_dir())


def recipe_problem(name):
    """Why the user's recipe `name` can't be used, or None. Only user recipes can have problems."""
    if name.startswith(BUILTIN_PREFIX):
        return f"names starting with '{BUILTIN_PREFIX}' are reserved for the databases that ship with rysy_dl"
    if name in standard_recipes():
        return f"rysy_dl has a standard recipe with the same name, {standard_recipes()[name]}"
    return None


def find_recipe(text):
    """
    The recipe for the database named by `text` ('NAME', '@NAME.sqlite', or 'NAME.sqlite'): a
    standard recipe, or one of the user's. A user's recipe can't share a name with a standard one or
    start with 'builtin_', so the same name always means the same recipe.

    :returns: The recipe's path.
    :raises RecipeError: If there is no such recipe, or the user's recipe has one of those problems.
    """
    name = recipe_name(text)
    user_path = user_recipes().get(name)
    if user_path is not None and recipe_problem(name):
        raise RecipeError(f"can't use your recipe {user_path}: {recipe_problem(name)}. Rename it.")
    path = standard_recipes().get(name) or user_path
    if path is None:
        known = sorted(set(standard_recipes()) | set(user_recipes()))
        raise RecipeError(f"no recipe named {name!r}: looked in {RECIPE_DIR} and {user_db_dir()}. "
                          f"Recipes: {', '.join(known) or '(none)'}")
    return path


def db_not_found_message(db_path):
    """
    The message for a database that doesn't exist. For an '@' name it says where the database was
    looked for and how to look elsewhere, since the name alone doesn't say.

    :param db_path: The db_path as given (before `resolve_db_path`).
    """
    if not is_at_name(db_path):
        return f"Circuit database not found: {db_path}"
    if is_builtin_name(db_path):
        return (f"Circuit database {db_path} not found in {DB_DIR}: names starting with "
                f"'@{BUILTIN_PREFIX}' are the databases that ship with rysy_dl, which are "
                f"{', '.join(builtin_names()) or '(none)'}")
    renamed = DB_DIR / (BUILTIN_PREFIX + db_path[1:])
    hint = (f" (Did you mean @{renamed.name}? The databases that ship with rysy_dl now have names "
            f"starting with '{BUILTIN_PREFIX}'.)" if renamed.exists() else "")
    try:
        find_recipe(db_path)
        hint += f" To build it, run: rysy_dl generate-dbs {recipe_name(db_path)}"
    except (RecipeError, OSError):
        pass
    if os.environ.get(DB_DIR_ENV_VAR):
        user_dir = f"{user_db_dir()} (from {DB_DIR_ENV_VAR})"
        advice = f"Put it in one of those folders, or change {DB_DIR_ENV_VAR} to the folder that holds it."
    else:
        user_dir = str(user_db_dir())
        advice = f"Put it in one of those folders, or set {DB_DIR_ENV_VAR} to the folder that holds it."
    return f"Circuit database {db_path} not found: looked in {DB_DIR} and {user_dir}. {advice}{hint}"
