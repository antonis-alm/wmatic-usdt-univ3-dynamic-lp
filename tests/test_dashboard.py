from __future__ import annotations

import importlib
import sys
from unittest.mock import MagicMock, patch


def _load_ui_module():
    sys.modules.setdefault("streamlit", MagicMock())
    sys.modules.setdefault("plotly", MagicMock())
    sys.modules.setdefault("plotly.graph_objects", MagicMock())
    sys.modules.setdefault("plotly.subplots", MagicMock())
    return importlib.import_module("dashboard.ui")


def test_lp_tokens_and_fee_parses_pool_and_fee_bps() -> None:
    ui = _load_ui_module()

    token0, token1, fee = ui._lp_tokens_and_fee({"pool": "WMATIC/USDT/500", "fee_tier": 500})

    assert token0 == "WMATIC"
    assert token1 == "USDT"
    assert fee == "0.05%"


def test_render_custom_dashboard_uses_uniswap_lp_template() -> None:
    ui = _load_ui_module()

    strategy_config = {
        "chain": "polygon",
        "protocol": "uniswap_v3",
        "pool": "WMATIC/USDT/500",
        "fee_tier": 500,
    }
    deployment_id = "dep-123"
    api_client = MagicMock()
    session_state = {"position_id": "42"}

    config_obj = object()
    prepared_state = {"position_id": "42", "is_active": True}

    with (
        patch("dashboard.ui.get_uniswap_v3_config", return_value=config_obj) as mock_get_config,
        patch("dashboard.ui.prepare_lp_session_state", return_value=prepared_state) as mock_prepare,
        patch("dashboard.ui.render_lp_dashboard") as mock_render,
        patch("dashboard.ui.st.title") as mock_title,
    ):
        ui.render_custom_dashboard(deployment_id, strategy_config, api_client, session_state)

    mock_get_config.assert_called_once_with(
        token0="WMATIC",
        token1="USDT",
        fee_tier="0.05%",
        chain="polygon",
    )
    mock_title.assert_called_once_with("WMATIC-USDT Dynamic LP Strategy")
    mock_prepare.assert_called_once_with(
        api_client,
        session_state=session_state,
        config=config_obj,
        deployment_id=deployment_id,
    )
    mock_render.assert_called_once_with(
        deployment_id,
        strategy_config,
        prepared_state,
        config_obj,
        api_client=api_client,
    )
