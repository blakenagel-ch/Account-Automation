# gsheets_bob_creation/view_builder.py

from __future__ import annotations
import pandas as pd
from typing import Dict, Any


def build_accounts_view(*, accounts_df: pd.DataFrame) -> pd.DataFrame:
    """
    Build the final, sheet-facing accounts view.

    Responsibilities:
      - Select and order columns
      - Rename columns to sheet-friendly names
      - Add blank assignment columns
      - Preserve account_rep_rank for optional sorting
    """
    if accounts_df is None or accounts_df.empty:
        return pd.DataFrame()

    df = accounts_df.copy()
    df.columns = df.columns.str.lower().str.strip()

    # -----------------------------
    # Ensure assignment columns exist
    # -----------------------------
    if "rep_assignment" not in df.columns:
        df["rep_assignment"] = ""
    if "bob_assignment" not in df.columns:
        df["bob_assignment"] = ""

    # -----------------------------
    # Column mapping (final order)
    # -----------------------------
    col_map = {
        # --- core identity ---
        "Account Name": "account_name",
        "Hiring Location": "hiring_location",
        "Current Account Owner": "account_owner",
        "Previous Owner": "previous_owner",
        "BoB Owner": "bob_owner",
        "Availability": "availability",
        "Rep Assignment": "rep_assignment",
        "BoB Assignment": "bob_assignment",
        #"GS Assigned Name": "gs_assigned_name",

        # --- type ---
        "Type": "account_type",

        # --- Contacts ---
        "Num Contacts": "num_active_direct_contacts",
        "Auto Tier": "auto_tier_account",

        # --- last 3 months (NEW) ---
        "L3M Opps": "l3m_opps",
        "L3M BPS": "l3m_bps",
        "L3M Admits": "l3m_admits",
        "L3M Activities": "l3m_activities",

        # --- last 6 months (NEW) ---
        "L6M Opps": "l6m_opps",
        "L6M BPS": "l6m_bps",
        "L6M Admits": "l6m_admits",
        "L6M Activities": "l6m_activities",

        # --- last 12 months (NEW) ---
        "L12M Opps": "l12m_opps",
        "L12M BPS": "l12m_bps",
        "L12M Admits": "l12m_admits",

        # --- all-time totals (NEW) ---
        "All-Time Opps": "all_time_opps",
        "All-Time BPS": "all_time_bps",
        "All-Time Admits": "all_time_admits",

        # --- address / geo ---
        "Street": "billing_street",
        "City": "billing_city",
        "ZIP": "zip",
        "County": "county",
        "State": "state",
        "Active Owner": "account_owner_is_active",
        "County FIPS": "county_fips",

        # Region: v2 uses pipe-delimited "regions_covering"
        "Region": "regions_covering",

        # Keep these if still present in your v2 designations
        "CBSA Title": "cbsa_title",
        "Metro Division Title": "metro_division_title",

        # --- IDs ---
        "Account SF ID": "salesforce_account_id",
        "Owner SF ID": "account_owner_id",
        "Ultimate Parent Account": "ultimate_parent_account",
        "Ultimate Parent Account ID": "ultimate_parent_account_id",
        #"GS Assigned ID": "gs_assigned_id",
    }

    # -----------------------------
    # Validate required columns
    # -----------------------------
    missing = [src for src in col_map.values() if src not in df.columns]
    if missing:
        available_cols = sorted(df.columns.tolist())
        raise KeyError(
            f"Missing expected columns for accounts view: {missing}\n"
            f"Available columns: {available_cols[:30]}{'...' if len(available_cols) > 30 else ''}"
        )

    # -----------------------------
    # Build ordered view
    # -----------------------------
    ordered_src_cols = [col_map[c] for c in col_map.keys()]
    accounts_view = df[ordered_src_cols].copy()
    accounts_view.columns = list(col_map.keys())

    # -----------------------------
    # Optional sorting (by owner then rank)
    # -----------------------------
    # your availability function outputs "owner_rank" (not account_rep_rank)
    sort_rank_col = None
    if "account_rep_rank" in df.columns:
        sort_rank_col = "account_rep_rank"
    elif "owner_rank" in df.columns:
        sort_rank_col = "owner_rank"

    if sort_rank_col is not None:
        accounts_view["_rank"] = df[sort_rank_col].values
        accounts_view = (
            accounts_view
            .sort_values(by=["Current Account Owner", "_rank"], ascending=[True, True])
            .drop(columns="_rank")
        )

    # -----------------------------
    # Cleanup / friendly fills
    # -----------------------------
    accounts_view["Previous Owner"] = accounts_view["Previous Owner"].fillna("")
    accounts_view["BoB Owner"] = accounts_view["BoB Owner"].fillna("").astype(str).str.replace("UNKNOWN", "", regex=False)
    accounts_view["Type"] = accounts_view["Type"].fillna("N/A")

    # If hiring_location is missing, fallback to county
    accounts_view["Hiring Location"] = accounts_view["Hiring Location"].fillna(accounts_view["County"])

    return accounts_view
