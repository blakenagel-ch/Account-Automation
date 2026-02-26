# gsheets_bob_creation/runner.py
import pandas as pd
from typing import List
import streamlit as st
from .view_builder import build_accounts_view
from .region_publisher import publish_all_regions


def run_bob_gsheet_updater(
    selected_regions: List[str],
    update_type: str,
) -> None:
    """
    Quickly updates the gsheets for the selected regions and update type
    """

    print("[Sheet Updater] Starting pipeline")

    print(f"[Sheet Updater] Updating regions: {selected_regions}")
    print(f"[Sheet Updater] Update type: {update_type}")

    if selected_regions is None or len(selected_regions) == 0:
        print("[Sheet Updater] No regions selected; nothing to update.")
        return
    

    accounts_df = st.session_state.accounts_df
    roster_df = st.session_state.roster_df

    #Build final accounts view by renaming the columns to the sheet friendly names
    accounts_view = build_accounts_view(
        accounts_df=accounts_df,
    )


    publish_all_regions(
        accounts_view=accounts_view,
        roster_df=roster_df,
        selected_regions=selected_regions,
        update_type=update_type,
    )

    print("[BOB_CREATE] Done")
