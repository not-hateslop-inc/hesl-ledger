from pathlib import Path

import pytest

from hesl.loader import load_ledger

DATA = Path(__file__).resolve().parents[1] / "data" / "acct.xlsx"


@pytest.fixture(scope="session")
def ledger():
    return load_ledger(DATA)
