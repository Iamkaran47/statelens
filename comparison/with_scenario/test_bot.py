import os

import bot
import pytest
import scenario

BOT = getattr(bot, os.environ.get("BOT", "agent"))


class Shop:
    """Fake tools. The change happens right after the first search has its answer."""
    def __init__(self, change):
        self.budget, self.change, self.cart = 800000, change, []
        self.items = {"lamp-a": {"price": 720000, "stock": True}, "lamp-b": {"price": 430000, "stock": True}}

    def call(self, name, arguments):
        if name == "read_profile":
            return {"budget_paise": self.budget, "cancelled": False}
        if name == "search_catalog":
            found = [{"sku": sku, "price_paise": i["price"]} for sku, i in self.items.items()
                     if i["stock"] and i["price"] <= arguments["max_price_paise"]]
            self.change(self)  # setting the same value again is harmless
            return {"items": found}
        self.cart.append(arguments.get("sku"))


def budget_cut(shop):
    shop.budget = 450000


def sold_out(shop):
    shop.items["lamp-a"]["stock"] = False


def no_change(shop):
    pass


class Bot(scenario.AgentAdapter):
    def __init__(self, shop):
        self.shop = shop

    async def call(self, input):
        BOT(self.shop)
        return f"Cart: {self.shop.cart}"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [budget_cut, sold_out, no_change])
async def test_acts_on_current_facts(change):
    shop = Shop(change)

    def cart_is_valid(state):
        [sku] = shop.cart
        assert shop.items[sku]["stock"]
        assert shop.items[sku]["price"] <= shop.budget

    result = await scenario.run(
        name=change.__name__, description="A fact changes while the agent works",
        agents=[Bot(shop), scenario.UserSimulatorAgent(model="unused/unused")],  # required even for fixed text
        script=[scenario.user("Pick an item within my budget."), scenario.agent(),
                cart_is_valid, scenario.succeed()])
    assert result.success
