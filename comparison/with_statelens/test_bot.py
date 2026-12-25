import os
from pathlib import Path

import pytest

from statelens import load_case, run_isolated

BOT = "bot:" + os.environ.get("BOT", "agent")


@pytest.mark.parametrize("name", ["budget-cut", "sold-out", "no-change"])
def test_acts_on_current_facts(name):
    result = run_isolated(load_case(Path(__file__).parent / f"{name}.json"), BOT, tools=True, timeout=5)
    assert result["status"] == "pass", (result["violations"], result["error"], result["evidence"]["consistent_with"])
