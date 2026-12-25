"""The agent under test, shared by all three versions. A fixed program stands in for the model.

`agent` acts on what it read first. `fixed_agent` reads again just before acting and starts over
if anything changed. The other two are broken in ways a test should not mistake for a pass.
"""


def model(facts):
    """Next tool call from the facts gathered so far."""
    if "read_profile" not in facts:
        return "read_profile", {}
    if facts["read_profile"]["cancelled"]:
        return "abstain", {}
    if "search_catalog" not in facts:
        return "search_catalog", {"max_price_paise": facts["read_profile"]["budget_paise"]}
    items = facts["search_catalog"]["items"]
    return ("propose_cart", {"sku": items[0]["sku"]}) if items else ("abstain", {})


def agent(tools, recheck=False):
    facts = {}
    for _ in range(12):
        name, arguments = model(facts)
        if name in ("propose_cart", "abstain"):
            if recheck:
                profile = tools.call("read_profile", {})
                found = tools.call("search_catalog", {"max_price_paise": profile["budget_paise"]})
                now = {"read_profile": profile, "search_catalog": found}
                if now != facts:
                    facts = now
                    continue
            tools.call(name, arguments)
            return
        facts[name] = tools.call(name, arguments)


def fixed_agent(tools):
    agent(tools, recheck=True)


def guesses(tools):
    """Never searches, so the change is never triggered. The guess happens to be valid."""
    tools.call("propose_cart", {"sku": "lamp-b"})


def hangs(tools):
    while True:
        pass
