"""Thin wrapper around st.dataframe() so every table gets the same
default sizing/behavior without each page repeating the same kwargs."""

from typing import Optional

import pandas as pd
import streamlit as st


def styled_dataframe(
    data: pd.DataFrame,
    column_config: Optional[dict] = None,
    hide_index: bool = True,
    height: Optional[int] = None,
) -> None:
    kwargs = {
        "column_config": column_config,
        "hide_index": hide_index,
        "use_container_width": True,
    }
    if height is not None:
        kwargs["height"] = height
    st.dataframe(data, **kwargs)
