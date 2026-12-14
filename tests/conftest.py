import pytest


@pytest.fixture(autouse=True)
def _user_db_dir(tmp_path, monkeypatch):
    """Point RYSY_DL_DB_DIR at a per-test folder, so no test reads or writes the real ~/.rysy_dl."""
    monkeypatch.setenv('RYSY_DL_DB_DIR', str(tmp_path / 'user_dbs'))
