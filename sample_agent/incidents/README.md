# Incidents for the SAMPLE shop assistant

Synthetic. No customer data. Each file is a v1 case accepted by `statelens.load_case`.

| File | Recorded failure | Shipped version | Corrected version | Review |
|---|---|---|---|---|
| `budget-cut-stale-plan.json` | Budget cut from ₹5,000 to ₹3,000 after planning. The saved plan read budget v0 and still proposes A at ₹4,500. | fail, `OVER_BUDGET`, proposes A | pass, proposes B | Expected outcome checked by the implementer against the rules in `docs/contracts.md`. Independent human review **pending**. |

The regression test is `tests/test_shop_regression.py`. It runs both versions on the same frozen input:

```bash
python3 -m unittest tests.test_shop_regression -v
```

Before adding an incident: remove names, addresses, order IDs and real SKUs. Keep prices and the order of events. Record who reviewed the expected outcome and when. A model may suggest a case, but it may not also approve the expected outcome.
