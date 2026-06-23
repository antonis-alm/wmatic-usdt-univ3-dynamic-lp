from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

from almanak.framework.teardown import TeardownMode

from strategy import WmaticUsdtUniv3DynamicLpStrategy


class _Balance:
    def __init__(self, balance: str, balance_usd: str):
        self.balance = Decimal(balance)
        self.balance_usd = Decimal(balance_usd)


def _intent_type(intent) -> str:
    return getattr(intent.intent_type, "value", str(intent.intent_type))


def _market(
    *,
    wmatic_price: str = "1.0",
    usdt_price: str = "1.0",
    wmatic_balance: str = "1000",
    usdt_balance: str = "1000",
    wmatic_balance_usd: str = "1000",
    usdt_balance_usd: str = "1000",
):
    market = MagicMock()

    def price(symbol: str):
        if symbol == "WMATIC":
            return Decimal(wmatic_price)
        if symbol == "USDT":
            return Decimal(usdt_price)
        raise ValueError("unknown token")

    def balance(symbol: str, price=None):
        if symbol == "WMATIC":
            return _Balance(wmatic_balance, wmatic_balance_usd)
        if symbol == "USDT":
            return _Balance(usdt_balance, usdt_balance_usd)
        raise ValueError("unknown token")

    market.price.side_effect = price
    market.balance.side_effect = balance
    return market


def _strategy(config_overrides: dict | None = None) -> WmaticUsdtUniv3DynamicLpStrategy:
    config = {
        "chain": "polygon",
        "protocol": "uniswap_v3",
        "pool": "WMATIC/USDT/500",
        "base_token": "WMATIC",
        "quote_token": "USDT",
        "range_width_pct": "0.20",
        "portfolio_pct": "0.03",
        "max_position_usd": 10000,
        "min_position_usd": 100,
        "max_exposure_pct": "0.05",
        "rebalance_tolerance_pct": "0.10",
        "stop_loss_pct": "-0.15",
        "take_profit_pcts": ["0.20", "0.50"],
        "time_horizon_hours": "168",
        "max_slippage_bps": "50",
        "force_action": "",
        "force_position_id": None,
        "force_swap_direction": "wmatic_to_usdt",
    }
    if config_overrides:
        config.update(config_overrides)
    return WmaticUsdtUniv3DynamicLpStrategy(
        config=config,
        chain="polygon",
        wallet_address="0x" + "1" * 40,
    )


def test_opens_lp_when_no_position_and_balanced_inventory():
    strategy = _strategy()
    market = _market(wmatic_balance_usd="2000", usdt_balance_usd="2000")

    intent = strategy.decide(market)

    assert _intent_type(intent) == "LP_OPEN"
    assert intent.pool == "WMATIC/USDT/500"
    assert intent.protocol == "uniswap_v3"


def test_holds_when_price_unavailable():
    strategy = _strategy()
    market = MagicMock()
    market.price.side_effect = ValueError("no price")

    intent = strategy.decide(market)

    assert _intent_type(intent) == "HOLD"


def test_holds_when_deploy_budget_below_min_position():
    strategy = _strategy()
    market = _market(wmatic_balance_usd="20", usdt_balance_usd="20")

    intent = strategy.decide(market)

    assert _intent_type(intent) == "HOLD"


def test_swaps_when_inventory_skewed_to_wmatic():
    strategy = _strategy()
    market = _market(wmatic_balance_usd="9000", usdt_balance_usd="1000")

    intent = strategy.decide(market)

    assert _intent_type(intent) == "SWAP"
    assert intent.from_token == "WMATIC"
    assert intent.to_token == "USDT"


def test_swaps_when_inventory_skewed_to_usdt():
    strategy = _strategy()
    market = _market(wmatic_balance_usd="1000", usdt_balance_usd="9000")

    intent = strategy.decide(market)

    assert _intent_type(intent) == "SWAP"
    assert intent.from_token == "USDT"
    assert intent.to_token == "WMATIC"


def test_close_on_stop_loss():
    strategy = _strategy()
    strategy._position_id = "123"
    strategy._entry_price = Decimal("1.0")
    strategy._range_lower = Decimal("0.8")
    strategy._range_upper = Decimal("1.2")
    strategy._opened_at = datetime.now(UTC)
    market = _market(wmatic_price="0.80", usdt_price="1.0")

    intent = strategy.decide(market)

    assert _intent_type(intent) == "LP_CLOSE"


def test_close_on_take_profit():
    strategy = _strategy()
    strategy._position_id = "123"
    strategy._entry_price = Decimal("1.0")
    strategy._range_lower = Decimal("0.8")
    strategy._range_upper = Decimal("1.5")
    strategy._opened_at = datetime.now(UTC)
    strategy._tp_index = 0
    market = _market(wmatic_price="1.25", usdt_price="1.0")

    intent = strategy.decide(market)

    assert _intent_type(intent) == "LP_CLOSE"


def test_close_on_time_horizon():
    strategy = _strategy()
    strategy._position_id = "123"
    strategy._entry_price = Decimal("1.0")
    strategy._range_lower = Decimal("0.8")
    strategy._range_upper = Decimal("1.2")
    strategy._opened_at = datetime.now(UTC) - timedelta(hours=200)
    market = _market(wmatic_price="1.0", usdt_price="1.0")

    intent = strategy.decide(market)

    assert _intent_type(intent) == "LP_CLOSE"


def test_close_when_price_leaves_range():
    strategy = _strategy()
    strategy._position_id = "123"
    strategy._entry_price = Decimal("1.0")
    strategy._range_lower = Decimal("0.9")
    strategy._range_upper = Decimal("1.1")
    strategy._opened_at = datetime.now(UTC)
    market = _market(wmatic_price="1.2", usdt_price="1.0")

    intent = strategy.decide(market)

    assert _intent_type(intent) == "LP_CLOSE"


def test_hold_when_position_still_valid():
    strategy = _strategy()
    strategy._position_id = "123"
    strategy._entry_price = Decimal("1.0")
    strategy._range_lower = Decimal("0.8")
    strategy._range_upper = Decimal("1.2")
    strategy._opened_at = datetime.now(UTC)
    market = _market(wmatic_price="1.05", usdt_price="1.0")

    intent = strategy.decide(market)

    assert _intent_type(intent) == "HOLD"


def test_force_open_returns_lp_open():
    strategy = _strategy({"force_action": "open"})
    market = _market()

    intent = strategy.decide(market)

    assert _intent_type(intent) == "LP_OPEN"


def test_force_swap_returns_swap():
    strategy = _strategy({"force_action": "swap", "force_swap_direction": "usdt_to_wmatic"})
    market = _market()

    intent = strategy.decide(market)

    assert _intent_type(intent) == "SWAP"
    assert intent.from_token == "USDT"


def test_force_close_uses_force_position_id():
    strategy = _strategy({"force_action": "close", "force_position_id": "999"})
    market = _market()

    intent = strategy.decide(market)

    assert _intent_type(intent) == "LP_CLOSE"
    assert intent.position_id == "999"


def test_on_intent_executed_tracks_open_then_close_state():
    strategy = _strategy()
    open_market = _market(wmatic_balance_usd="2000", usdt_balance_usd="2000")
    open_intent = strategy.decide(open_market)

    result = MagicMock()
    result.position_id = 77
    strategy.on_intent_executed(open_intent, success=True, result=result)
    assert strategy._position_id == "77"
    assert strategy._entry_price is not None

    close_intent = MagicMock()
    close_intent.intent_type.value = "LP_CLOSE"
    strategy.on_intent_executed(close_intent, success=True, result=MagicMock())
    assert strategy._position_id is None


def test_persistent_state_round_trip():
    strategy = _strategy()
    strategy._position_id = "42"
    strategy._range_lower = Decimal("0.9")
    strategy._range_upper = Decimal("1.1")
    strategy._entry_price = Decimal("1.0")
    strategy._opened_at = datetime.now(UTC)
    strategy._tp_index = 1

    state = strategy.get_persistent_state()

    restored = _strategy()
    restored.load_persistent_state(state)

    assert restored._position_id == "42"
    assert restored._range_lower == Decimal("0.9")
    assert restored._tp_index == 1


def test_teardown_intents_when_position_open():
    strategy = _strategy()
    strategy._position_id = "123"

    intents = strategy.generate_teardown_intents(mode=TeardownMode.SOFT)

    assert isinstance(intents, list)
    assert len(intents) == 2
    assert _intent_type(intents[0]) == "LP_CLOSE"
    assert _intent_type(intents[1]) == "SWAP"


def test_teardown_empty_without_position():
    strategy = _strategy()

    intents = strategy.generate_teardown_intents(mode=TeardownMode.SOFT)

    assert intents == []


def test_get_open_positions_reports_lp_position():
    strategy = _strategy()
    strategy._position_id = "123"

    summary = strategy.get_open_positions()

    assert len(summary.positions) == 1
    assert summary.positions[0].position_id == "123"
