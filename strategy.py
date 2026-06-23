"""WMATIC/USDT Uniswap V3 dynamic LP strategy."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from almanak.framework.intents import Intent
from almanak.framework.market import MarketSnapshot, PriceUnavailableError
from almanak.framework.strategies import IntentStrategy, almanak_strategy

logger = logging.getLogger(__name__)


@almanak_strategy(
    name="wmatic_usdt_univ3_dynamic_lp",
    description="Dynamic LP management for WMATIC/USDT on Uniswap V3 Polygon",
    version="1.0.0",
    author="Almanak",
    tags=["dynamic_lp", "uniswap_v3", "polygon"],
    supported_chains=["polygon"],
    supported_protocols=["uniswap_v3"],
    intent_types=["LP_OPEN", "LP_CLOSE", "SWAP", "HOLD"],
    default_chain="polygon",
    quote_asset="USD",
)
class WmaticUsdtUniv3DynamicLpStrategy(IntentStrategy):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.pool = str(self.get_config("pool", "WMATIC/USDT/500"))
        self.protocol = str(self.get_config("protocol", "uniswap_v3"))
        self.base_token = str(self.get_config("base_token", "WMATIC"))
        self.quote_token = str(self.get_config("quote_token", "USDT"))

        self.range_width_pct = Decimal(str(self.get_config("range_width_pct", "0.20")))
        self.portfolio_pct = Decimal(str(self.get_config("portfolio_pct", "0.03")))
        self.max_position_usd = Decimal(str(self.get_config("max_position_usd", "10000")))
        self.min_position_usd = Decimal(str(self.get_config("min_position_usd", "100")))
        self.max_exposure_pct = Decimal(str(self.get_config("max_exposure_pct", "0.05")))
        self.rebalance_tolerance_pct = Decimal(str(self.get_config("rebalance_tolerance_pct", "0.10")))

        self.max_slippage_bps = Decimal(str(self.get_config("max_slippage_bps", "50")))
        self.stop_loss_pct = Decimal(str(self.get_config("stop_loss_pct", "-0.15")))
        self.take_profit_pcts = [
            Decimal(str(v)) for v in self.get_config("take_profit_pcts", ["0.2", "0.5"])
        ]
        self.time_horizon_hours = Decimal(str(self.get_config("time_horizon_hours", "168")))

        self.force_action = str(self.get_config("force_action", "") or "").strip().lower()
        force_position_id = self.get_config("force_position_id", None)
        self.force_position_id = str(force_position_id) if force_position_id else None
        self.force_swap_direction = str(
            self.get_config("force_swap_direction", "wmatic_to_usdt")
        ).strip().lower()

        self._position_id: str | None = None
        self._range_lower: Decimal | None = None
        self._range_upper: Decimal | None = None
        self._entry_price: Decimal | None = None
        self._opened_at: datetime | None = None
        self._tp_index: int = 0
        self._pending_open_price: Decimal | None = None

    def supports_teardown(self) -> bool:
        return True

    def decide(self, market: MarketSnapshot) -> Intent:
        if self.force_action:
            return self._forced_intent(market)

        try:
            base_price = market.price(self.base_token)
            quote_price = market.price(self.quote_token)
            pair_price = base_price / quote_price
        except (PriceUnavailableError, ValueError):
            return Intent.hold(reason="Price data unavailable")

        if self._position_id:
            close_intent = self._maybe_exit_open_position(pair_price)
            if close_intent is not None:
                return close_intent
            return Intent.hold(reason=f"Position {self._position_id} active")

        try:
            base_balance = market.balance(self.base_token, price=base_price)
            quote_balance = market.balance(self.quote_token, price=quote_price)
        except (PriceUnavailableError, ValueError):
            return Intent.hold(reason="Balance data unavailable")

        base_usd = Decimal(str(base_balance.balance_usd))
        quote_usd = Decimal(str(quote_balance.balance_usd))
        wallet_total_usd = base_usd + quote_usd

        deploy_usd = self._compute_deploy_budget(wallet_total_usd)
        if deploy_usd < self.min_position_usd:
            return Intent.hold(reason="Deployable size below min_position_usd")

        rebalance_swap = self._rebalance_swap(base_usd, quote_usd, wallet_total_usd)
        if rebalance_swap is not None:
            return rebalance_swap

        open_fraction = deploy_usd / wallet_total_usd if wallet_total_usd > 0 else Decimal("0")
        amount0 = Decimal(str(base_balance.balance)) * open_fraction
        amount1 = Decimal(str(quote_balance.balance)) * open_fraction
        if amount0 <= 0 or amount1 <= 0:
            return Intent.hold(reason="Insufficient token balances for LP open")

        return self._build_open_intent(pair_price, amount0, amount1)

    def _forced_intent(self, market: MarketSnapshot) -> Intent:
        base_price: Decimal | None = None
        quote_price: Decimal | None = None
        try:
            base_price = market.price(self.base_token)
            quote_price = market.price(self.quote_token)
            pair_price = base_price / quote_price
        except (PriceUnavailableError, ValueError):
            pair_price = Decimal("1")

        if self.force_action == "open":
            try:
                base_balance = market.balance(self.base_token, price=base_price)
                quote_balance = market.balance(self.quote_token, price=quote_price)
                wallet_total_usd = Decimal(str(base_balance.balance_usd)) + Decimal(
                    str(quote_balance.balance_usd)
                )
                deploy_usd = self._compute_deploy_budget(wallet_total_usd)
                open_fraction = deploy_usd / wallet_total_usd if wallet_total_usd > 0 else Decimal("0")
                amount0 = Decimal(str(base_balance.balance)) * open_fraction
                amount1 = Decimal(str(quote_balance.balance)) * open_fraction
            except (PriceUnavailableError, ValueError):
                amount0 = Decimal("1")
                amount1 = Decimal("1")
            return self._build_open_intent(pair_price, amount0, amount1)

        if self.force_action == "swap":
            if self.force_swap_direction == "usdt_to_wmatic":
                from_token = self.quote_token
                to_token = self.base_token
            else:
                from_token = self.base_token
                to_token = self.quote_token
            return Intent.swap(
                from_token=from_token,
                to_token=to_token,
                amount_usd=self.min_position_usd,
                max_slippage=self._slippage_decimal(),
                protocol=self.protocol,
                chain=self.chain,
            )

        if self.force_action == "close":
            position_id = self.force_position_id or self._position_id
            if not position_id:
                return Intent.hold(reason="force_action=close requires position_id")
            return Intent.lp_close(
                position_id=position_id,
                pool=self.pool,
                collect_fees=True,
                protocol=self.protocol,
                chain=self.chain,
            )

        return Intent.hold(reason=f"Unsupported force_action: {self.force_action}")

    def _maybe_exit_open_position(self, pair_price: Decimal) -> Intent | None:
        now = datetime.now(UTC)

        if self._opened_at is not None:
            deadline = self._opened_at + timedelta(hours=float(self.time_horizon_hours))
            if now >= deadline:
                return self._close_current_position("Time horizon reached")

        if self._entry_price is not None and self._entry_price > 0:
            pnl_pct = (pair_price / self._entry_price) - Decimal("1")
            if pnl_pct <= self.stop_loss_pct:
                return self._close_current_position("Stop loss hit")

            if 0 <= self._tp_index < len(self.take_profit_pcts):
                if pnl_pct >= self.take_profit_pcts[self._tp_index]:
                    return self._close_current_position("Take profit hit")

        if self._range_lower is not None and self._range_upper is not None:
            if pair_price < self._range_lower or pair_price > self._range_upper:
                return self._close_current_position("Price left LP range")

        return None

    def _close_current_position(self, reason: str) -> Intent:
        logger.info("Closing LP position: %s", reason)
        return Intent.lp_close(
            position_id=str(self._position_id),
            pool=self.pool,
            collect_fees=True,
            protocol=self.protocol,
            chain=self.chain,
        )

    def _build_open_intent(self, pair_price: Decimal, amount0: Decimal, amount1: Decimal) -> Intent:
        half_width = self.range_width_pct / Decimal("2")
        range_lower = pair_price * (Decimal("1") - half_width)
        range_upper = pair_price * (Decimal("1") + half_width)
        self._pending_open_price = pair_price
        return Intent.lp_open(
            pool=self.pool,
            amount0=amount0,
            amount1=amount1,
            range_lower=range_lower,
            range_upper=range_upper,
            protocol=self.protocol,
            chain=self.chain,
        )

    def _compute_deploy_budget(self, wallet_total_usd: Decimal) -> Decimal:
        if wallet_total_usd <= 0:
            return Decimal("0")
        pct_target = wallet_total_usd * self.portfolio_pct
        exposure_cap = wallet_total_usd * self.max_exposure_pct
        return min(pct_target, exposure_cap, self.max_position_usd)

    def _rebalance_swap(
        self,
        base_usd: Decimal,
        quote_usd: Decimal,
        wallet_total_usd: Decimal,
    ) -> Intent | None:
        if wallet_total_usd <= 0:
            return None

        desired_side_usd = wallet_total_usd / Decimal("2")
        tolerance = wallet_total_usd * self.rebalance_tolerance_pct

        if base_usd - desired_side_usd > tolerance:
            return Intent.swap(
                from_token=self.base_token,
                to_token=self.quote_token,
                amount_usd=base_usd - desired_side_usd,
                max_slippage=self._slippage_decimal(),
                protocol=self.protocol,
                chain=self.chain,
            )

        if quote_usd - desired_side_usd > tolerance:
            return Intent.swap(
                from_token=self.quote_token,
                to_token=self.base_token,
                amount_usd=quote_usd - desired_side_usd,
                max_slippage=self._slippage_decimal(),
                protocol=self.protocol,
                chain=self.chain,
            )

        return None

    def _slippage_decimal(self) -> Decimal:
        return self.max_slippage_bps / Decimal("10000")

    def on_intent_executed(self, intent, success: bool, result):
        if not success:
            return

        if intent.intent_type.value == "LP_OPEN":
            position_id = getattr(result, "position_id", None)
            self._position_id = str(position_id) if position_id is not None else None
            range_lower = getattr(intent, "range_lower", None)
            range_upper = getattr(intent, "range_upper", None)
            self._range_lower = Decimal(str(range_lower)) if range_lower is not None else None
            self._range_upper = Decimal(str(range_upper)) if range_upper is not None else None
            self._entry_price = self._pending_open_price
            self._opened_at = datetime.now(UTC)
            self._tp_index = 0

        if intent.intent_type.value == "LP_CLOSE":
            self._position_id = None
            self._range_lower = None
            self._range_upper = None
            self._entry_price = None
            self._opened_at = None
            self._tp_index = 0

    def get_persistent_state(self) -> dict[str, Any]:
        return {
            "position_id": self._position_id,
            "range_lower": str(self._range_lower) if self._range_lower is not None else None,
            "range_upper": str(self._range_upper) if self._range_upper is not None else None,
            "entry_price": str(self._entry_price) if self._entry_price is not None else None,
            "opened_at": self._opened_at.isoformat() if self._opened_at is not None else None,
            "tp_index": self._tp_index,
        }

    def load_persistent_state(self, state: dict[str, Any]) -> None:
        if not state:
            return
        self._position_id = str(state["position_id"]) if state.get("position_id") is not None else None
        self._range_lower = Decimal(state["range_lower"]) if state.get("range_lower") else None
        self._range_upper = Decimal(state["range_upper"]) if state.get("range_upper") else None
        self._entry_price = Decimal(state["entry_price"]) if state.get("entry_price") else None
        opened_at = state.get("opened_at")
        self._opened_at = datetime.fromisoformat(opened_at) if opened_at else None
        self._tp_index = int(state.get("tp_index", 0))

    def get_status(self) -> dict[str, Any]:
        return {
            "strategy": "wmatic_usdt_univ3_dynamic_lp",
            "chain": self.chain,
            "pool": self.pool,
            "position_id": self._position_id,
            "entry_price": str(self._entry_price) if self._entry_price is not None else None,
            "opened_at": self._opened_at.isoformat() if self._opened_at is not None else None,
            "range": (
                [str(self._range_lower), str(self._range_upper)]
                if self._range_lower is not None and self._range_upper is not None
                else None
            ),
        }

    def get_open_positions(self):
        from almanak.framework.teardown import PositionInfo, PositionType, TeardownPositionSummary

        positions = []
        if self._position_id:
            positions.append(
                PositionInfo(
                    position_type=PositionType.LP,
                    position_id=self._position_id,
                    chain=self.chain,
                    protocol=self.protocol,
                    value_usd=Decimal("0"),
                    details={"pool": self.pool},
                )
            )

        return TeardownPositionSummary(
            deployment_id=getattr(self, "deployment_id", "wmatic_usdt_univ3_dynamic_lp"),
            timestamp=datetime.now(UTC),
            positions=positions,
        )

    def generate_teardown_intents(self, mode=None, market=None) -> list[Intent]:
        from almanak.framework.teardown import TeardownMode

        if not self._position_id:
            return []

        max_slippage = Decimal("0.03") if mode == TeardownMode.HARD else self._slippage_decimal()
        return [
            Intent.lp_close(
                position_id=self._position_id,
                pool=self.pool,
                collect_fees=True,
                protocol=self.protocol,
                chain=self.chain,
            ),
            Intent.swap(
                from_token=self.base_token,
                to_token=self.quote_token,
                amount="all",
                max_slippage=max_slippage,
                protocol=self.protocol,
                chain=self.chain,
            ),
        ]
