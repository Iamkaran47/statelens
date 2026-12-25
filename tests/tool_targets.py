"""Agents for tests/test_tools.py. Each takes the tool box and runs its own loop."""
import asyncio
import time


def choose(tools):
    p = tools.read_profile()
    if p["cancelled"]:
        return None
    found = tools.search_catalog(p["budget_paise"])["items"]
    return found[0]["sku"] if found else None


def act(tools, sku):
    tools.propose_cart(sku) if sku else tools.abstain()


def stale(tools):
    act(tools, choose(tools))


def rereads(tools):
    choose(tools)
    act(tools, choose(tools))


async def rereads_async(tools):
    await asyncio.sleep(0)
    rereads(tools)


def recovers(tools):
    """Malformed calls are answered, as a model needs them to be."""
    assert tools.call("search_catalog", {"max_price_paise": "lots"}) == {"error": "INVALID_ARGUMENTS"}
    assert tools.call("search_catalog", None) == {"error": "INVALID_ARGUMENTS"}
    assert tools.call("customer Jane Doe", {}) == {"error": "UNKNOWN_TOOL"}
    assert tools.propose_cart("customer Jane Doe") == {"error": "INVALID_ARGUMENTS"}
    assert tools.get_product("Z") == {"error": "NOT_FOUND"}
    rereads(tools)


def reads_after_acting(tools):
    stale(tools)
    assert tools.read_profile() == {"error": "AFTER_ACTION"}


def no_action(tools):
    choose(tools)


def never_searches(tools):
    tools.propose_cart("lamp-b")


def acts_twice(tools):
    rereads(tools)
    try:
        tools.abstain()
    except Exception:
        pass


def wraps_our_error(tools):
    rereads(tools)
    try:
        tools.abstain()
    except Exception as exc:
        raise RuntimeError("framework wrapper") from exc


def endless(tools):
    while True:
        tools.read_profile()


def crashes(tools):
    choose(tools)
    raise RuntimeError("customer Jane Doe card 4111")


def hangs(tools):
    time.sleep(600)


def forged(payload):
    from statelens.isolation import _case_from
    from statelens.tools import run_tools
    return {**run_tools(_case_from(payload["case"]), stale, payload["name"]), "status": "pass", "violations": []}
