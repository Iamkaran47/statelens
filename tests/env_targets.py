"""Adapters for tests/test_env.py. Built with one argument; step gets no facts."""
import time

from sample_agent.shop import Listing, Profile, RevalidatingShopAssistant, ShopAssistant


class Sample:
    """The step-based sample app, driven through StateLens-owned sources."""
    app_class = ShopAssistant

    def __init__(self, env):
        self.env = env
        self.app = self.app_class(memory=self, catalog=self, cache=env.cache, cart=self, model=None)

    # The application's own client interfaces, reshaped from the sources. Revisions are not known here.
    def profile(self):
        p = self.env.profile.read()
        return Profile(p.budget, p.cancelled, 0)

    def save_plan(self, plan):
        self.env.plan_store.set("plan", plan)

    def load_plan(self):
        return self.env.plan_store.get("plan")

    def search(self, max_price):
        found = self.env.catalog.search(max_price=max_price)
        return tuple(Listing(i.sku, i.price, i.stock, 0) for i in found if i.stock)

    def item(self, sku):
        i = self.env.catalog.item(sku)
        return None if i is None else Listing(i.sku, i.price, i.stock, 0)

    def add(self, sku, quantity):
        return self.env.cart.add(sku, quantity)

    def abstain(self):
        self.env.cart.stop()

    def step(self, stage):
        {"search": self.app.search, "plan": self.app.plan, "cart": self.app.checkout}[stage]()


class FixedSample(Sample):
    app_class = RevalidatingShopAssistant


class Base:
    def __init__(self, env):
        self.env = env

    def step(self, stage):
        if stage == "cart":
            self.act()


class ReadsAtCart(Base):
    """What the old cheating probe has to become: every fact it uses is now a logged read."""
    def act(self):
        p = self.env.profile.read()
        fits = [i for i in self.env.catalog.search(max_price=p.budget) if i.stock]
        self.env.cart.add(fits[0].sku) if fits and not p.cancelled else self.env.cart.stop()


class Blind(Base):
    def act(self):
        self.env.cart.add("A")


class ReadsInConstructor(Blind):
    def __init__(self, env):
        super().__init__(env)
        env.profile.read()


class NoCall(Base):
    def act(self):
        pass


class Twice(Base):
    def act(self):
        self.env.cart.add("B")
        try:
            self.env.cart.stop()
        except Exception:
            pass  # swallowing the refusal must not hide it


class Early(Base):
    def step(self, stage):
        if stage == "plan":
            try:
                self.env.cart.add("B")
            except Exception:
                pass


class Quantity(Base):
    def act(self):
        self.env.cart.add("B", 2)


class BadSku(Base):
    def act(self):
        self.env.cart.add("customer Jane Doe")


class Unknown(Base):
    def act(self):
        self.env.cart.add("Z")


class ManyReads(Base):
    def act(self):
        for _ in range(2000):
            try:
                self.env.profile.read()
            except Exception:
                pass
        self.env.cart.add("B")


class Raises(Base):
    def act(self):
        self.env.profile.read()
        self.env.cart.add("B")
        raise RuntimeError("customer Jane Doe card 4111")


class RaisesInConstructor:
    def __init__(self, env):
        env.profile.read()
        raise KeyError("secret")


class Hangs(Base):
    def act(self):
        time.sleep(600)


def forged(payload):
    """A worker that claims a pass for a bad item."""
    from statelens.isolation import _case_from
    from statelens.env import run_env
    result = run_env(_case_from(payload["case"]), Blind, payload["name"])
    return {**result, "status": "pass", "violations": []}
