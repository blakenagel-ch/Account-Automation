import pandas as pd
from typing import Optional
import gspread
from google.oauth2 import service_account
from pathlib import Path

# Google Sheet configuration
ORG_STRUCTURE_SPREADSHEET_ID = "1TN3z2HQ7OmET_PFgCBBPnKERRFGWIbIJOQbH6MUJTuU"
CURRENT_ROSTER_SHEET = "current_roster_v2"

def get_gspread_client(
    creds_path: str = "credentials/google_api_key.json",
) -> gspread.Client:
    """
    Auth using your local service account file, same approach as GoogleConnector.
    """
    creds_file = Path(creds_path)
    if not creds_file.exists():
        raise FileNotFoundError(f"Google service account json not found: {creds_file.resolve()}")

    scope = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]

    creds = service_account.Credentials.from_service_account_file(str(creds_file)).with_scopes(scope)
    return gspread.authorize(creds)


def get_current_roster_sheet() -> pd.DataFrame:
    """Get the current roster sheet as a pandas DataFrame."""
    client = get_gspread_client()
    worksheet = client.open_by_key(ORG_STRUCTURE_SPREADSHEET_ID).worksheet(CURRENT_ROSTER_SHEET)
    values = worksheet.get_all_values()
    
    if not values:
        return pd.DataFrame()
    
    # First row as headers, rest as data
    df = pd.DataFrame(values[1:], columns=values[0])
    return df


def add_availability(accounts_df: pd.DataFrame, roster_df: pd.DataFrame) -> pd.DataFrame:
    if accounts_df is None or accounts_df.empty:
        return pd.DataFrame()

    df = accounts_df.copy()
    df.columns = df.columns.str.lower().str.strip()

    roster = roster_df.copy()
    roster.columns = roster.columns.str.lower().str.strip()

    # ---- Required columns ----
    if "account_owner_id" not in df.columns:
        raise KeyError("accounts_df must have 'account_owner_id' column")
    if "sf_id" not in roster.columns:
        raise KeyError("roster_df must have 'sf_id' column")

    # ---- Ensure ranking metric columns exist ----
    rank_cols = [
        "l3m_bps",
        "l3m_opps",
        "l6m_bps",
        "l6m_opps",
        "all_time_opps",
        "all_time_bps",
        "all_time_activities",
    ]
    for c in rank_cols:
        if c not in df.columns:
            df[c] = 0

    # ---- Normalize / coerce ----
    df["account_owner_id"] = df["account_owner_id"].astype(str).str.strip()
    for c in rank_cols:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)

    roster["sf_id"] = roster["sf_id"].astype(str).str.strip()

    # Keep only needed roster fields
    keep_cols = ["sf_id"]
    for c in ["productive_status", "super_region", "region"]:
        if c in roster.columns:
            keep_cols.append(c)

    roster_small = roster[keep_cols].drop_duplicates(subset=["sf_id"]).copy()

    # Prefix roster columns (except sf_id which is join key)
    roster_small = roster_small.rename(columns={c: f"roster_{c}" for c in roster_small.columns if c != "sf_id"})

    merged = df.merge(
        roster_small,
        left_on="account_owner_id",
        right_on="sf_id",
        how="left",
    )

    # ---- Flags for "in roster" and "productive" ----
    merged["in_roster"] = merged["sf_id"].notna()

    merged["roster_productive_status"] = pd.to_numeric(
        merged.get("roster_productive_status", 0), errors="coerce"
    ).fillna(0).astype(int)

    merged["is_productive_rep"] = merged["in_roster"] & (merged["roster_productive_status"] == 1)

    # ---- Normalize roster text fields safely (used for availability logic) ----
    merged["roster_super_region"] = merged.get("roster_super_region", "").fillna("").astype(str).str.strip()
    merged["roster_region"] = merged.get("roster_region", "").fillna("").astype(str).str.strip()

    # ---- Rank accounts within each owner using the new multi-column priority ----
    merged = merged.sort_values(
        by=["account_owner_id"] + rank_cols,
        ascending=[True] + [False] * len(rank_cols),
        kind="mergesort",  # stable/deterministic
    )
    merged["owner_rank"] = merged.groupby("account_owner_id").cumcount() + 1

    # Default availability
    merged["availability"] = "Open"

    # 1) Partnerships (based on roster segmentation)
    mask_partnerships = merged["roster_super_region"].eq("National Accounts")
    merged.loc[mask_partnerships, "availability"] = "Partnerships"

    # 2) ARM (based on roster segmentation)
    mask_arm = (~mask_partnerships) & merged["roster_region"].eq("Account Relationship Manager")
    merged.loc[mask_arm, "availability"] = "ARM"

    # 3) CE: top 25 vs rest (per CE owner), using SAME ranking logic
    mask_ce = (~mask_partnerships) & (~mask_arm) & merged["roster_region"].eq("Community Engagement")

    # Because merged is already sorted by the rank priority within owner,
    # cumcount() within the CE subset gives CE rank per owner.
    merged["ce_rank"] = pd.NA
    merged.loc[mask_ce, "ce_rank"] = (
        merged.loc[mask_ce]
        .groupby("account_owner_id")
        .cumcount()
        .add(1)
        .astype(int)
        .values
    )

    merged.loc[mask_ce & (merged["ce_rank"] <= 25), "availability"] = "CE Top 25"
    merged.loc[mask_ce & (merged["ce_rank"] > 25), "availability"] = "CE"

    # 4) Productive reps (remaining): Top 55 vs Open
    remaining_mask = (~mask_partnerships) & (~mask_arm) & (~mask_ce)
    mask_top55 = remaining_mask & merged["is_productive_rep"] & (merged["owner_rank"] <= 55)
    merged.loc[mask_top55, "availability"] = "Top 55 Account"

    # ---- Cleanup ----
    drop_cols = [c for c in merged.columns if c.startswith("roster_")]
    drop_cols += ["sf_id", "in_roster", "is_productive_rep", "ce_rank"]
    drop_cols = [c for c in drop_cols if c in merged.columns]

    return merged.drop(columns=drop_cols)






