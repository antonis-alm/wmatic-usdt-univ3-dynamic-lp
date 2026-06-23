"""Streamlit dashboard for WMATIC/USDT Uniswap V3 dynamic LP strategy."""

from __future__ import annotations

from typing import Any

try:
    import streamlit as st
except ModuleNotFoundError:  # pragma: no cover
    class _StreamlitFallback:
        @staticmethod
        def title(*_args: Any, **_kwargs: Any) -> None:
            return None

    st = _StreamlitFallback()

from almanak.framework.dashboard.templates import (
    get_uniswap_v3_config,
    prepare_lp_session_state,
    render_lp_dashboard,
)

_FEE_BPS_TO_PCT = {
    "100": "0.01%",
    "500": "0.05%",
    "3000": "0.30%",
    "10000": "1.00%",
}


def _normalize_fee_tier(value: Any) -> str:
    if isinstance(value, str) and value.endswith("%"):
        return value
    try:
        bps = int(str(value))
    except (TypeError, ValueError):
        return "0.30%"
    return _FEE_BPS_TO_PCT.get(str(bps), f"{bps / 10000:.2f}%")


def _lp_tokens_and_fee(strategy_config: dict[str, Any]) -> tuple[str, str, str]:
    pool = str(strategy_config.get("pool", "WMATIC/USDT/500"))
    fallback_fee = _normalize_fee_tier(strategy_config.get("fee_tier", 500))
    parts = [part.strip() for part in pool.split("/") if part.strip()]

    if len(parts) >= 3:
        return parts[0], parts[1], _normalize_fee_tier(parts[2])
    if len(parts) == 2:
        return parts[0], parts[1], fallback_fee
    return "WMATIC", "USDT", fallback_fee


def render_custom_dashboard(
    deployment_id: str,
    strategy_config: dict[str, Any],
    api_client: Any,
    session_state: dict[str, Any],
) -> None:
    token0, token1, fee_tier = _lp_tokens_and_fee(strategy_config)

    config = get_uniswap_v3_config(
        token0=token0,
        token1=token1,
        fee_tier=fee_tier,
        chain=str(strategy_config.get("chain", "polygon")),
    )

    st.title("WMATIC-USDT Dynamic LP Strategy")

    prepared_state = prepare_lp_session_state(
        api_client,
        session_state=session_state,
        config=config,
        deployment_id=deployment_id,
    )

    render_lp_dashboard(
        deployment_id,
        strategy_config,
        prepared_state,
        config,
        api_client=api_client,
    )
