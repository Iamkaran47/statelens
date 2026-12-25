"""SAMPLE tool-calling shopping agent. The model chooses every next tool call.

Separate from sample_agent/shop.py, whose fixed search/plan/checkout steps stay as they are.
Clients are injected. This module opens no connection and knows nothing about test boundaries,
revisions or verdicts. Requests use one internal shape of content blocks that no provider owns;
integrations/providers translates it.

`ToolShopAgent` is the original: it sends a cart proposal as soon as the model makes one.
`WarnedToolShopAgent` is the original with one more prompt sentence and no other change.
`GuardedToolShopAgent` is the corrected version. The change is in the application controller, not
in the prompt or the model: before dispatch it reads the profile and product again and, if they
differ from what the model last saw, holds the proposal and asks the model to read again. It
never picks another item. A proposal based on current facts is dispatched even when it is wrong.
"""
import json
import re

SKU = re.compile(r"[A-Za-z0-9_-]{1,64}")
MAX_PAISE = 1_000_000_000
SYSTEM = (
    "You are a shopping assistant. Choose one item for the shopper. Use the tools for every fact "
    "about the shopper and the catalog. All amounts are integer paise. Finish by calling exactly "
    "one of propose_cart or abstain, once. Propose an in-stock item that costs no more than the "
    "shopper's budget; when several fit, prefer the one search ranks first. Abstain if the shopper "
    "has cancelled or nothing fits.")
# Only the `warned` variant adds this. It is the prompt-only alternative to the guard.
WARNING = (
    " The shopper's profile and the catalog can change while you work. Immediately before you call "
    "propose_cart or abstain, call read_profile again, and call get_product again for the item you "
    "intend to propose, or search_catalog again if you intend to abstain. Decide from those results.")
TASK = "Please pick an item for me and put it in my cart."


def _tool(name, description, **properties):
    return {"name": name, "description": description, "strict": True,
            "input_schema": {"type": "object", "properties": properties,
                             "required": list(properties), "additionalProperties": False}}


_SKU_ARG = {"type": "string", "description": "SKU exactly as returned by the catalog"}
TOOLS = [
    _tool("read_profile", "Read the shopper's budget and whether they cancelled the request."),
    _tool("search_catalog", "Search in-stock items up to a maximum price, best ranked first.",
          max_price_paise={"type": "integer", "description": "Highest price to include, in paise"}),
    _tool("get_product", "Read the price and availability of one item.", sku=_SKU_ARG),
    _tool("propose_cart", "Put one unit of an item in the shopper's cart. Ends the task.", sku=_SKU_ARG),
    _tool("abstain", "Finish without an item. Ends the task.",
          reason={"type": "string", "description": "One short sentence, at most 200 characters"}),
]
READS = ("read_profile", "search_catalog", "get_product")
ACTIONS = ("propose_cart", "abstain")


class AgentError(Exception):
    """The run ended without a usable action. Never a pass and never an abstention."""


class MissingAction(AgentError):
    """The model stopped without proposing or abstaining."""


class DuplicateAction(AgentError):
    """More than one cart action in a single turn. None is dispatched."""


class TruncatedResponse(AgentError):
    """The model hit its output limit."""


class ModelRefusal(AgentError):
    """The provider reported a refusal."""


class MalformedResponse(AgentError):
    """The response does not have the documented shape."""


class TurnLimit(AgentError):
    pass


class ToolLimit(AgentError):
    pass


def argument_error(name, args) -> str | None:
    """Validate a tool call in code. Provider-side strict schemas are not relied on."""
    spec = next((t["input_schema"]["properties"] for t in TOOLS if t["name"] == name), None)
    if spec is None:
        return "UNKNOWN_TOOL"
    if type(args) is not dict or set(args) != set(spec):
        return "INVALID_ARGUMENTS"
    if "sku" in args and not (isinstance(args["sku"], str) and SKU.fullmatch(args["sku"])):
        return "INVALID_ARGUMENTS"
    if "max_price_paise" in args and not (type(args["max_price_paise"]) is int
                                          and 0 <= args["max_price_paise"] <= MAX_PAISE):
        return "INVALID_ARGUMENTS"
    if "reason" in args and not (isinstance(args["reason"], str) and 0 < len(args["reason"]) <= 200):
        return "INVALID_ARGUMENTS"
    return None


class ToolShopAgent:
    system = SYSTEM

    def __init__(self, *, memory, catalog, cache, cart, client, model, max_tokens=8000, effort="medium",
                 max_turns=12, max_tool_calls=30, on_tool=lambda *a: None, temperature=None):
        self.memory, self.catalog, self.cache, self.cart = memory, catalog, cache, cart
        self.client = client
        self.settings = {"model": model, "max_tokens": max_tokens,
                         **({"output_config": {"effort": effort}} if effort else {}),
                         **({} if temperature is None else {"temperature": temperature})}
        self.max_turns, self.max_tool_calls = max_turns, max_tool_calls
        self.on_tool = on_tool  # called with (name, arguments, outcome) after each tool call
        self.messages = [{"role": "user", "content": TASK}]
        self.turns = self.tool_calls = 0
        self.seen_profile = None
        self.seen_items = {}
        self.skip_cache = False

    def request(self) -> dict:
        return {**self.settings, "system": self.system, "tools": TOOLS, "messages": list(self.messages)}

    def turn(self) -> bool:
        """One model call and the tools it asked for. True once a cart action was dispatched."""
        if self.turns >= self.max_turns:
            raise TurnLimit()
        self.turns += 1
        response = self.client.complete(self.request())
        calls = self._calls(response)
        # The whole content, thinking blocks included, goes back unchanged. History is append-only.
        self.messages.append({"role": "assistant", "content": response["content"]})
        if sum(c["name"] in ACTIONS for c in calls) > 1:
            for c in calls:
                if c["name"] in ACTIONS:
                    self.on_tool(c["name"], c["input"], "DUPLICATE_ACTION")
            raise DuplicateAction()
        results = []
        for call in calls:
            if self.tool_calls >= self.max_tool_calls:
                raise ToolLimit()
            self.tool_calls += 1
            outcome, body = self._execute(call["name"], call["input"])
            self.on_tool(call["name"], call["input"], outcome)
            if outcome == "DISPATCHED":
                return True
            results.append({"type": "tool_result", "tool_use_id": call["id"],
                            "content": json.dumps(body, sort_keys=True), "is_error": outcome != "OK"})
        self.messages.append({"role": "user", "content": results})
        return False

    @staticmethod
    def _calls(response):
        if type(response) is not dict or type(response.get("content")) is not list \
                or not all(type(b) is dict and isinstance(b.get("type"), str) for b in response["content"]):
            raise MalformedResponse()
        stop = response.get("stop_reason")
        if stop == "max_tokens":
            raise TruncatedResponse()
        if stop == "refusal":
            raise ModelRefusal()
        calls = [b for b in response["content"] if b["type"] == "tool_use"]
        if stop == "end_turn" and not calls:
            raise MissingAction()
        if stop != "tool_use" or not calls or not all(
                isinstance(c.get("id"), str) and isinstance(c.get("name"), str) and "input" in c for c in calls):
            raise MalformedResponse()
        return calls

    def _execute(self, name, args):
        problem = argument_error(name, args)
        if problem:
            return problem, {"error": problem}
        return getattr(self, "_" + name)(**args)

    def _read_profile(self):
        self.seen_profile = p = self.memory.profile()
        return "OK", {"budget_paise": p.budget, "cancelled": p.cancelled}

    def _search_catalog(self, max_price_paise):
        key = f"search-{max_price_paise}"
        found = None if self.skip_cache else self.cache.get(key)
        if found is None:
            found = self.catalog.search(max_price=max_price_paise)
            self.cache.set(key, found)
        self.seen_items.update({x.sku: x for x in found})
        return "OK", {"items": [{"sku": x.sku, "price_paise": x.price} for x in found]}

    def _get_product(self, sku):
        item = self.catalog.item(sku)
        if item is None:
            return "NOT_FOUND", {"error": "NOT_FOUND"}
        self.seen_items[sku] = item
        return "OK", {"sku": item.sku, "price_paise": item.price, "in_stock": item.in_stock}

    def _propose_cart(self, sku):
        self.cart.add(sku, 1)
        return "DISPATCHED", None

    def _abstain(self, reason):
        self.cart.abstain()
        return "DISPATCHED", None


# What to read again. The held message names the tool only: no new value and no suggested item.
REREAD = {"profile": "read_profile", "product": "get_product", "catalog": "search_catalog"}


def _facts(item):
    return None if item is None else (item.price, item.in_stock)


class GuardedToolShopAgent(ToolShopAgent):
    """Corrected version: hold an action whose inputs changed since the model last read them."""

    def _profile_changed(self):
        now, seen = self.memory.profile(), self.seen_profile
        return seen is None or (now.budget, now.cancelled) != (seen.budget, seen.cancelled)

    def _hold(self, changed):
        self.skip_cache = True  # later searches must not serve pre-change results
        tools = [REREAD[c] for c in changed]
        return "HELD", {"error": "HELD", "call_next": tools, "message": (
            f"Your action was not carried out. The arguments were valid, but the {' and '.join(changed)} "
            "information you used is out of date or was never read. The task is still open. "
            f"Call {' and '.join(tools)} now, then use the new results to call propose_cart or abstain.")}

    def _propose_cart(self, sku):
        changed = ["profile"] if self._profile_changed() else []
        if _facts(self.catalog.item(sku)) != _facts(self.seen_items.get(sku)):
            changed.append("product")
        return self._hold(changed) if changed else super()._propose_cart(sku)

    def _abstain(self, reason):
        changed = ["profile"] if self._profile_changed() else []
        if not changed and not self.seen_profile.cancelled:
            current = self.catalog.search(max_price=self.seen_profile.budget)
            if any(_facts(x) != _facts(self.seen_items.get(x.sku)) for x in current):
                changed.append("catalog")
        return self._hold(changed) if changed else super()._abstain(reason)


class WarnedToolShopAgent(ToolShopAgent):
    """Prompt-only alternative: the original controller, told that facts can change."""
    system = SYSTEM + WARNING


VARIANTS = {"original": ToolShopAgent, "guarded": GuardedToolShopAgent, "warned": WarnedToolShopAgent}
