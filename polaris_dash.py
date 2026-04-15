from datetime import date
import streamlit as st
from gsheet_account_uploader.uploader import get_assignment_summary
from snowflake_classes.snowflake_connectorv2 import fetch_cache
from snowflake_classes.outreach_roles import get_current_roster_sheet, add_availability
from gsheet_ids import REGION_TO_SHEET_ID
from gsheets_bob_creation.sheet_updater import run_bob_gsheet_updater
from streamlit_helpers.uploading_display import build_salesforce_reassign_upload_df, designate_cold_warm_adjustments, save_upload_csv, summarize_assignments_by_rep
import pandas as pd
from account_logic.auto_assigner_v2 import build_assignments_df


#set up accounts and roster if they aren't already set up
if "accounts_df" not in st.session_state or "roster_df" not in st.session_state:
    roster_df = get_current_roster_sheet()
    st.session_state.roster_df = roster_df
    accounts_df = fetch_cache()
    accounts_df = add_availability(accounts_df, roster_df)
    # add auto account assignments
    #accounts_df = build_assignments_df(accounts_df)
    #add availability
    st.session_state.accounts_df = accounts_df
else:
    accounts_df = st.session_state.accounts_df
    roster_df = st.session_state.roster_df

#set up everything for the uploader as well
if "assignment_summary" not in st.session_state:
    st.session_state.assignment_summary = None
    st.session_state.assignments_df = pd.DataFrame()
    st.session_state.selected_tab_names = []
    st.session_state.selected_region = None



st.set_page_config(layout="wide")
st.title("Blake's Dash V4")

col1, col2 = st.columns([1,3])


#Print the roster at the bottom in a table view
st.dataframe(st.session_state.roster_df, width='stretch', hide_index=True)

with col1:
    # Region Gsheet Updater container
    with st.container(border=True):

        region_updater, assignement_reader = st.tabs(["Region Updater", "Assignment Reader"])
        
        with region_updater:
            st.subheader("Region Updater")
            # Multiselect for regions
            region_options = list(REGION_TO_SHEET_ID.keys())
            selected_regions = st.multiselect(
                "Select Regions",
                options=region_options,
                default=[],
                help="Select one or more regions to update"
            )
            
            # Selectbox for update type
            update_type = st.selectbox(
                "Update Type",
                options=["Accounts and Reps", "Just Accounts"],
                help="Choose whether to update accounts and reps or just accounts"
            )

            if st.button("Update Regions"):
                run_bob_gsheet_updater(selected_regions, update_type)

        with assignement_reader:
            st.subheader("Assignment Reader")
            # Multiselect for regions
            region_options = list(REGION_TO_SHEET_ID.keys())
            selected_region = st.selectbox(
                "Select Region",
                options=region_options,
                index=None,
                placeholder="Choose a region...",
                help="Select one regions sheet to read assignments from"
            )

            if st.button("Read Assignments"):
                assignment_summary = get_assignment_summary(sheet_id=REGION_TO_SHEET_ID[selected_region])
                st.session_state.assignment_summary = assignment_summary
                st.session_state.selected_region = selected_region

with col2:

    with st.container(border=True):

        tab_selector, overall_summary = st.tabs(["Tab Selector", "Assignments Summary"])

        with tab_selector:
            st.subheader("Select Tabs and Preview Assignments")

            assignment_summary = st.session_state.assignment_summary  # dict: tab_name -> df

            if not assignment_summary:
                st.info("Read assignments first.")
            else:
                selector_rows = []

                for tab_name, df in assignment_summary.items():
                    if df is None or df.empty:
                        continue

                    total_rows = len(df)
                    missing_sf = 0
                    if "rep_assigned_sf_id" in df.columns:
                        missing_sf = int((df["rep_assigned_sf_id"].fillna("").astype(str).str.strip() == "").sum())

                    unique_reps = int(
                        df["Rep Assignment"].fillna("").astype(str).str.strip().replace("", pd.NA).dropna().nunique()
                    )

                    selector_rows.append({
                        "Tab": tab_name,
                        "Rows with Rep Assignment": total_rows,
                        "Unique Rep Targets": unique_reps,
                        "Missing SF ID Mappings": missing_sf,
                    })

                selector_df = pd.DataFrame(selector_rows).sort_values(
                    ["Missing SF ID Mappings", "Rows with Rep Assignment"],
                    ascending=[False, False],
                )

                st.dataframe(selector_df, width='stretch', hide_index=True)
                st.divider()

                # Checkboxes
                for tab_name, df in assignment_summary.items():
                    if df is None or df.empty:
                        continue

                    checked = tab_name in st.session_state.selected_tab_names
                    new_checked = st.checkbox(
                        f"{tab_name} ({len(df)} rows)",
                        value=checked,
                        key=f"tab_select_{tab_name}",
                    )

                    if new_checked and tab_name not in st.session_state.selected_tab_names:
                        st.session_state.selected_tab_names.append(tab_name)
                    if (not new_checked) and tab_name in st.session_state.selected_tab_names:
                        st.session_state.selected_tab_names.remove(tab_name)

                    with st.expander(f"Preview: assignments in {tab_name}", expanded=False):
                        st.dataframe(
                            summarize_assignments_by_rep(df),
                            width='stretch',
                            hide_index=True
                        )

                st.divider()

                # Add Assignments button (build one big df)
                colA, colB = st.columns([1, 1])
                with colA:
                    if st.button("Add Assignments", type="primary"):
                        selected_tabs = st.session_state.selected_tab_names
                        region = st.session_state.selected_region

                        if not region:
                            st.warning("Select a region first.")
                        elif not selected_tabs:
                            st.warning("Select at least one tab.")
                        else:
                            dfs = []
                            for tab in selected_tabs:
                                df = assignment_summary.get(tab)
                                if df is None or df.empty:
                                    continue

                                dfs.append(
                                    df.assign(
                                        source_tab=tab,
                                        region=region,
                                    )
                                )

                            if dfs:
                                new_rows = pd.concat(dfs, ignore_index=True)

                                # APPEND and drop duplicates
                                combined = (
                                    pd.concat(
                                        [st.session_state.assignments_df, new_rows],
                                        ignore_index=True,
                                    )
                                    .drop_duplicates(
                                        subset=[
                                            "Account SF ID",
                                        ],
                                        keep="first",
                                    )
                                    .reset_index(drop=True)
                                )

                                st.session_state.assignments_df = combined

                with colB:
                    if st.button("Clear Assignments"):
                        region = st.session_state.selected_region

                        if not region:
                            st.warning("Select a region first.")
                        else:
                            df = st.session_state.assignments_df
                            if df is not None and not df.empty and "region" in df.columns:
                                st.session_state.assignments_df = df[df["region"] != region].reset_index(drop=True)
        
        with overall_summary:
            st.subheader("Assignments Summary")

            assignments_df = st.session_state.assignments_df

            if assignments_df is None or assignments_df.empty:
                st.info("Click Add Assignments after selecting tabs.")
            else:
                # ---- Normalize Availability once ----
                avail = assignments_df.get("Availability", pd.Series([""] * len(assignments_df)))
                avail = avail.fillna("").astype(str)

                # counts
                total_rows = len(assignments_df)
                partnerships_count = int(avail.str.contains("Partnerships", case=False, na=False).sum())
                cearm_count = int(
                    avail.str.contains(r"\b(?:CE|ARM)\b", case=False, na=False).sum()
                )

                # ---- Metrics row (horizontal) ----
                m1, m2, m2b, m3 = st.columns([1.2, 1.2, 0.7, 1.2])

                with m1:
                    st.metric("Total assignment rows", total_rows)

                with m2:
                    st.metric("Partnerships accounts", partnerships_count)

                with m2b:
                    # Remove partnerships rows from the running assignments_df
                    if st.button("Remove", key="remove_partnerships"):
                        if "Availability" in st.session_state.assignments_df.columns:
                            df = st.session_state.assignments_df
                            mask = df["Availability"].fillna("").astype(str).str.contains("Partnerships", case=False, na=False)
                            st.session_state.assignments_df = df.loc[~mask].reset_index(drop=True)
                            st.rerun()
                        else:
                            st.warning("No Availability column found to filter Partnerships.")

                with m3:
                    st.metric("CE/ARM", cearm_count)

                st.divider()

                # Overall breakdown by rep across ALL selected tabs
                st.dataframe(
                    summarize_assignments_by_rep(st.session_state.assignments_df),
                    width='stretch',
                    hide_index=True
                )

                with st.expander("Show full assignment rows", expanded=False):
                    st.dataframe(st.session_state.assignments_df, width='stretch')

            st.divider()

            col1, col2 = st.columns([1, 1])

            today_str = date.today().strftime("%Y-%m-%d")
            default_stub = f"{today_str}_account_assigner"

            with col1:

                sf_name = st.text_input(
                    "Salesforce upload file name",
                    placeholder=default_stub,
                    key="sf_upload_name",
                    help="Leave blank to use the default format."
                )
                
                if st.button("Generate Salesforce Upload CSV", type="primary"):
                    try:

                        chosen_name = sf_name or default_stub

                        upload_df = build_salesforce_reassign_upload_df(assignments_df)
                        saved_path = save_upload_csv(upload_df, folder="assignments_csvs", prefix=chosen_name)

                        st.success(f"Saved CSV to: {saved_path}")
                        st.dataframe(upload_df, width='stretch', hide_index=True)

                    except Exception as e:
                        st.error(str(e))
            with col2:

                cw_name = st.text_input(
                    "Cold/Warm designations file name",
                    placeholder=default_stub,
                    key="cw_upload_name",
                    help="Leave blank to use the default format."
                )

                if st.button("Generate Cold/Warm Designations CSV", type="primary"):
                    try:

                        chosen_name = cw_name or default_stub

                        cold_warm_df, saved_path = designate_cold_warm_adjustments(assignments_df, accounts_df=accounts_df, roster_df=roster_df, file_name=chosen_name)
                        st.success(f"Saved CSV to: {saved_path}")
                        st.dataframe(cold_warm_df, width='stretch', hide_index=True)
                    except Exception as e:
                        st.error(str(e))

                        

