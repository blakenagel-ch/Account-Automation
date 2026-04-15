import pandas as pd
import streamlit as st
import numpy as np

from snowflake_classes.outreach_roles import add_availability, get_current_roster_sheet
from snowflake_classes.snowflake_connectorv2 import fetch_cache
from account_logic.rep_distance import haversine_miles


def build_assignments_df(account_df: pd.DataFrame) -> pd.DataFrame:
    if account_df is None or account_df.empty:
        all_accounts = pd.read_csv("cached_data/sf_accounts_2026-01-08.csv")
    else:
        all_accounts = account_df.copy()

    all_accounts.columns = all_accounts.columns.str.lower().str.strip()

    # ---- Columns we need (new naming) ----
    needed_cols = [
        "account_name",
        "account_owner_id",
        "account_owner",
        "previous_owner",
        "bob_owner",
        "salesforce_account_id",
        "zip",
        "auto_tier_account",
        "regions_covering",
        "availability",
        "zip_latitude",
        "zip_longitude",
        "account_type",      # NEW
        "l3m_bps",
        "l3m_opps",
        "l3m_activities",
        "l6m_bps",
        "l6m_opps",
        "l6m_admits",        # NEW
        "l6m_activities",
        "l12m_bps",          # NEW
        "all_time_bps",
        "all_time_opps",
        "all_time_admits",   # optional if you ever use it
        "all_time_activities",
        "county",
        "state",
        "county_fips",
    ]

    # If some optional cols don't exist, create them as 0/blank so code won't break
    for c in needed_cols:
        if c not in all_accounts.columns:
            if c in {"regions_covering", "availability", "account_owner", "auto_tier_account"}:
                all_accounts[c] = ""
            elif c in {"zip_latitude", "zip_longitude"}:
                all_accounts[c] = np.nan
            else:
                all_accounts[c] = 0

    all_accounts = all_accounts[needed_cols].copy()

    # Ensure output cols exist on the master df
    if "closest_rep_id" not in all_accounts.columns:
        all_accounts["closest_rep_id"] = ""
    if "closest_rep_distance" not in all_accounts.columns:
        all_accounts["closest_rep_distance"] = np.nan

    roster = st.session_state.roster_df.copy()
    roster.columns = roster.columns.str.lower().str.strip()

    rev_super_regions = ["Northwest", "Southwest", "Northeast", "Southeast", "West Central", "East Central"]
    roster_regions = roster[roster["super_region"].isin(rev_super_regions)]["region"].dropna().unique().tolist()

    MAX_ACCOUNTS_PER_REP = 150
    NEAREST_K_REPS = 5
    MAX_DISTANCE_MILES = 75

    OWNER_COL = "account_owner_id"
    ACCOUNT_ID_COL = "salesforce_account_id"
    REP_ID_COL = "sf_id"
    SCORE_COL = "account_score"

    # ---- Numeric coercion for metrics ----
    metric_cols = [
        "l3m_bps", "l3m_opps", "l3m_activities",
        "l6m_bps", "l6m_opps", "l6m_activities",
        "all_time_bps", "all_time_opps", "all_time_activities",
    ]
    # numeric coercion (include the new ones)
    for c in ["l6m_bps","l6m_opps","l6m_admits","l12m_bps","all_time_opps"]:
        all_accounts[c] = pd.to_numeric(all_accounts[c], errors="coerce").fillna(0)

    acct_type = all_accounts["account_type"].fillna("").astype(str).str.strip().str.lower()
    type_bonus = acct_type.isin({
        "hospital",
        "outpatient practice",
        "residential treatment program",
    }).astype(int) * 10

    all_accounts["account_score"] = (
        5.0 * all_accounts["l6m_bps"]
        + 3.0 * all_accounts["l6m_opps"]
        + 2.0 * all_accounts["l6m_admits"]
        + 2.0 * all_accounts["l12m_bps"]
        + 1.0 * all_accounts["all_time_opps"]
        + type_bonus
    )

    # ---- DEBUG EXPORT (after score calculation) ----
    cols_to_export = [
    "account_name","salesforce_account_id","account_owner","previous_owner","bob_owner","availability",
    "account_type","account_subtype","account_score",
    "l3m_opps","l3m_bps","l3m_admits","l3m_activities",
    "l6m_opps","l6m_bps","l6m_admits","l6m_activities",
    "l12m_opps","l12m_bps","l12m_admits","l12m_activities",
    "all_time_opps","all_time_bps","all_time_admits","all_time_activities",
    "zip","county","state","county_fips"
    ]

    existing_cols = [c for c in cols_to_export if c in all_accounts.columns]
    all_accounts[existing_cols].to_csv("account_export_with_score.csv", index=False)

    # Helper: does a pipe-delimited regions_covering include region?
    def region_in_covering(series: pd.Series, region: str) -> pd.Series:
        # exact token match on pipes (avoid "West" matching "Northwest")
        s = series.fillna("").astype(str).str.strip()
        token = region.strip()
        pattern = rf"(?:^|\|){re.escape(token)}(?:\||$)"
        return s.eq(token) | s.str.contains(pattern, regex=True)

    import re

    for region in roster_regions:
        # reps: region + not TAD + productive
        reps = roster[
            (roster["region"] == region)
            & (roster["title_clean"] != "TAD")
            & (roster["productive_status"].astype(str) == "1")
        ].copy()

        # accounts: region membership + not Partnerships
        accts = all_accounts[
            region_in_covering(all_accounts["regions_covering"], region)
            & (all_accounts["availability"] != "Partnerships")
        ].copy()

        # convert coords to numeric
        reps["rep_lat"] = pd.to_numeric(reps["zip_lat"], errors="coerce")
        reps["rep_long"] = pd.to_numeric(reps["zip_long"], errors="coerce")
        reps[REP_ID_COL] = reps[REP_ID_COL].astype(str).str.strip()
        reps = reps.dropna(subset=["rep_lat", "rep_long"])

        # convert account coords to numeric
        accts["acct_lat"] = pd.to_numeric(accts["zip_latitude"], errors="coerce")
        accts["acct_long"] = pd.to_numeric(accts["zip_longitude"], errors="coerce")
        accts[ACCOUNT_ID_COL] = accts[ACCOUNT_ID_COL].astype(str).str.strip()

        # initialize assignment cols
        accts["assigned_rep_id"] = ""
        accts["assigned_distance"] = np.nan

        # ---------- 1) LOCK Top 55 to current owners ----------
        top55_mask = accts["availability"].eq("Top 55 Account")
        accts.loc[top55_mask, "assigned_rep_id"] = (
            accts.loc[top55_mask, OWNER_COL].astype("string").fillna("").str.strip()
        )

        # ---------- 2) Initialize rep loads from locked accounts ----------
        rep_account_count = (
            accts[accts["assigned_rep_id"].ne("")]
            .groupby("assigned_rep_id")
            .size()
            .to_dict()
        )

        accts[SCORE_COL] = pd.to_numeric(accts[SCORE_COL], errors="coerce").fillna(0)
        rep_score_sum = (
            accts[accts["assigned_rep_id"].ne("")]
            .groupby("assigned_rep_id")[SCORE_COL]
            .sum()
            .to_dict()
        )

        for rep_id in reps[REP_ID_COL].tolist():
            rep_account_count.setdefault(rep_id, 0)
            rep_score_sum.setdefault(rep_id, 0.0)

        # assignable: not top55 and has coords
        assignable_mask = (
            accts["availability"].ne("Top 55 Account")
            & accts["acct_lat"].notna()
            & accts["acct_long"].notna()
        )
        assignable = accts[assignable_mask].copy()
        assignable.sort_values(by=SCORE_COL, ascending=False, inplace=True)

        rep_rows = reps[[REP_ID_COL, "rep_lat", "rep_long"]].to_dict("records")

        for idx, a in assignable.iterrows():
            acct_lat = a["acct_lat"]
            acct_long = a["acct_long"]
            acct_score = float(a[SCORE_COL])

            candidates = []
            for r in rep_rows:
                rep_id = r[REP_ID_COL]

                if rep_account_count.get(rep_id, 0) >= MAX_ACCOUNTS_PER_REP:
                    continue

                d = haversine_miles(acct_lat, acct_long, r["rep_lat"], r["rep_long"])
                if pd.isna(d):
                    continue
                if MAX_DISTANCE_MILES is not None and d > MAX_DISTANCE_MILES:
                    continue

                candidates.append((rep_id, float(d)))

            if not candidates:
                continue

            candidates.sort(key=lambda x: x[1])
            candidates = candidates[:NEAREST_K_REPS]

            candidates.sort(key=lambda x: (rep_score_sum.get(x[0], 0.0), x[1]))
            chosen_rep_id, chosen_dist = candidates[0]

            accts.at[idx, "assigned_rep_id"] = chosen_rep_id
            accts.at[idx, "assigned_distance"] = chosen_dist

            rep_account_count[chosen_rep_id] = rep_account_count.get(chosen_rep_id, 0) + 1
            rep_score_sum[chosen_rep_id] = rep_score_sum.get(chosen_rep_id, 0.0) + acct_score

        accts.drop(columns=["acct_lat", "acct_long"], inplace=True, errors="ignore")

        # write back to master
        all_accounts.loc[accts.index, ["closest_rep_id", "closest_rep_distance"]] = \
            accts[["assigned_rep_id", "assigned_distance"]].values

    # ---- FINAL OUTPUT DF ----
    rep_name_map = (
        roster[["sf_id", "name"]]
        .dropna(subset=["sf_id"])
        .assign(sf_id=lambda d: d["sf_id"].astype(str).str.strip())
        .drop_duplicates(subset=["sf_id"])
        .set_index("sf_id")["name"]
        .to_dict()
    )

    all_accounts["closest_rep_id"] = all_accounts["closest_rep_id"].astype("string").fillna("").str.strip()
    is_assigned = all_accounts["closest_rep_id"].ne("")

    all_accounts["gs_assigned_id"] = ""
    all_accounts.loc[is_assigned, "gs_assigned_id"] = all_accounts.loc[is_assigned, "closest_rep_id"]

    all_accounts["gs_assigned_name"] = "CE/ARM"
    all_accounts.loc[is_assigned, "gs_assigned_name"] = (
        all_accounts.loc[is_assigned, "closest_rep_id"].map(rep_name_map).fillna("CE/ARM")
    )

    # --- mapping df ---
    out_df = all_accounts.rename(columns={"salesforce_account_id": "account_salesforce_id"})[
        ["account_salesforce_id", "gs_assigned_name", "gs_assigned_id"]
    ].copy()

    # --- merge mapping back into the ORIGINAL df (full columns) ---
    full = account_df.copy()
    full.columns = full.columns.str.lower().str.strip()

    out_df["account_salesforce_id"] = out_df["account_salesforce_id"].astype("string").fillna("").str.strip()
    full["salesforce_account_id"] = full["salesforce_account_id"].astype("string").fillna("").str.strip()

    full = full.merge(
        out_df.rename(columns={"account_salesforce_id": "salesforce_account_id"}),
        on="salesforce_account_id",
        how="left",
    )

    # friendly defaults
    full["gs_assigned_id"] = full["gs_assigned_id"].fillna("").astype("string")
    full["gs_assigned_name"] = full["gs_assigned_name"].fillna("CE/ARM").astype("string")

    return full


if __name__ == "__main__":
    accounts_df = fetch_cache()

    roster_df = get_current_roster_sheet()
    accounts_df = add_availability(accounts_df, roster_df)

    st.session_state.roster_df = roster_df

    build_assignments_df(accounts_df)







