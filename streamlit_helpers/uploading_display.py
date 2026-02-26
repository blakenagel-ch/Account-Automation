from typing import Optional, Tuple
import pandas as pd
import os
from datetime import datetime


def summarize_assignments_by_rep(df: pd.DataFrame) -> pd.DataFrame:
    """Returns counts by Rep Assignment for one df."""
    if df is None or df.empty or "Rep Assignment" not in df.columns:
        return pd.DataFrame(columns=["Rep Assignment", "Accounts"])

    out = (
        df.groupby("Rep Assignment", dropna=False)
        .size()
        .reset_index(name="Accounts")
        .sort_values("Accounts", ascending=False)
        .reset_index(drop=True)
    )
    return out

def build_salesforce_reassign_upload_df(assignments_df: pd.DataFrame) -> pd.DataFrame:
    """
    Output columns (in order):
      1) Id  (Account SF ID)
      2) OwnerID (rep_assigned_sf_id)
      3) Book_of_Business_Owner_c

    Rules:
      - OwnerID always = rep_assigned_sf_id
      - If BoB Assignment == "Yes" -> Book_of_Business_Owner_c = rep_assigned_sf_id
      - Else -> Book_of_Business_Owner_c = " " (single space) to clear prior value
    """
    REQUIRED = ["Account SF ID", "rep_assigned_sf_id", "BoB Assignment"]
    missing = [c for c in REQUIRED if c not in assignments_df.columns]
    if missing:
        raise ValueError(f"assignments_df missing required columns: {missing}")

    out = assignments_df.copy()

    #remove rows where rep_assigned_sf_id is blank
    out = out[out["rep_assigned_sf_id"] != ""]
    

    # normalize
    out["Account SF ID"] = out["Account SF ID"].fillna("").astype(str).str.strip()
    out["rep_assigned_sf_id"] = out["rep_assigned_sf_id"].fillna("").astype(str).str.strip()
    out["BoB Assignment"] = out["BoB Assignment"].fillna("").astype(str).str.strip()

    # basic validation: these are required for reassignment
    bad_accounts = out["Account SF ID"].eq("")
    bad_owner = out["rep_assigned_sf_id"].eq("")
    if bad_accounts.any() or bad_owner.any():
        # show a helpful subset in the UI caller; raise here to prevent a broken upload
        raise ValueError(
            f"Cannot build CSV: blank Account SF ID rows={int(bad_accounts.sum())}, "
            f"blank rep_assigned_sf_id rows={int(bad_owner.sum())}"
        )

    upload = pd.DataFrame()
    upload["Id"] = out["Account SF ID"]
    upload["OwnerID"] = out["rep_assigned_sf_id"]

    # Book of Business rule:
    is_bob_yes = out["BoB Assignment"].str.lower().eq("yes")
    upload["Book_of_Business_Owner_c"] = " "  # single space to clear old value
    upload.loc[is_bob_yes, "Book_of_Business_Owner_c"] = out.loc[is_bob_yes, "rep_assigned_sf_id"]

    # optional: dedupe on Id (keep last)
    upload = upload.drop_duplicates(subset=["Id"], keep="last").reset_index(drop=True)

    return upload

def save_upload_csv(upload_df: pd.DataFrame, *, folder: str = "assignments_csvs", prefix: str = "sf_reassign") -> str:
    os.makedirs(folder, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(folder, f"{prefix}_{ts}.csv")
    upload_df.to_csv(path, index=False)
    return path

def designate_cold_warm_adjustments(
    assignments_df: pd.DataFrame,
    *,
    accounts_df: pd.DataFrame,
    roster_df: pd.DataFrame,
    output_folder: str = "cold_warm_designations",
    filename_prefix: str = "cold_warm_designations",
    # assignments_df columns
    losing_owner_col: str = "Owner SF ID",
    new_owner_col: str = "rep_assigned_sf_id",
    l6m_bps_col: str = "L6M BPS",
    # roster_df columns
    roster_sf_id_col: str = "sf_id",
    roster_name_col: str = "name",
    roster_status_col: str = "status",
    roster_productive_col: str = "productive_status",
    # accounts_df columns
    accounts_owner_col: str = "account_owner_id",
    accounts_l6m_bps_col: str = "l6m_bps",
    file_name: str = "cold_warm_designations",
) -> Tuple[pd.DataFrame, str]:
    """
    Builds a cold/warm adjustment table for reps losing accounts.

    Steps:
      1) Filter to rows where the owner is changing (losing_owner_col != new_owner_col)
      2) For each losing owner SF ID:
           - L6M BPS Lost = sum of l6m_bps_col for rows they lose
           - Total L6M BPS = sum of accounts_l6m_bps_col in accounts_df for that rep
           - % Lost = Lost / Total (0 if total=0)
           - Months on Cold Market Rates based on % Lost thresholds
      3) Keep only reps that are Active and productive in roster_df
      4) Save CSV and return (df, path)

    Output columns:
      Rep, SF ID, L6M BPS Lost, Total L6M BPS, % Lost, Months on Cold Market Rates
    """

    # -------------------------
    # Basic validation
    # -------------------------
    if assignments_df is None or assignments_df.empty:
        raise ValueError("assignments_df is empty; nothing to designate.")
    if accounts_df is None or accounts_df.empty:
        raise ValueError("accounts_df is empty; cannot compute total L6M BPS per rep.")
    if roster_df is None or roster_df.empty:
        raise ValueError("roster_df is empty; cannot validate reps against roster.")

    missing_assign = {losing_owner_col, new_owner_col, l6m_bps_col} - set(assignments_df.columns)
    if missing_assign:
        raise ValueError(f"assignments_df missing required columns: {sorted(missing_assign)}")

    missing_accounts = {accounts_owner_col, accounts_l6m_bps_col} - set(accounts_df.columns)
    if missing_accounts:
        raise ValueError(f"accounts_df missing required columns: {sorted(missing_accounts)}")

    if roster_sf_id_col not in roster_df.columns:
        raise ValueError(f"roster_df missing required column: {roster_sf_id_col}")

    # -------------------------
    # 1) Filter to only reassigned rows (losing owner != new owner)
    # -------------------------
    a = assignments_df.copy()
    a[losing_owner_col] = a[losing_owner_col].fillna("").astype(str).str.strip()
    a[new_owner_col] = a[new_owner_col].fillna("").astype(str).str.strip()
    a[l6m_bps_col] = pd.to_numeric(a[l6m_bps_col], errors="coerce").fillna(0.0)

    a = a[
        (a[losing_owner_col] != "")
        & (a[new_owner_col] != "")
        & (a[losing_owner_col] != a[new_owner_col])
    ].copy()

    # If no one is losing accounts, return empty csv
    if a.empty:
        out = pd.DataFrame(
            columns=[
                "Rep",
                "SF ID",
                "L6M BPS Lost",
                "Total L6M BPS",
                "% Lost",
                "Months on Cold Market Rates",
            ]
        )
        os.makedirs(output_folder, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = os.path.join(output_folder, f"{filename_prefix}_{ts}.csv")
        out.to_csv(path, index=False)
        return out, path

    # -------------------------
    # 2) L6M BPS lost by losing rep
    # -------------------------
    lost_by_owner = (
        a.groupby(losing_owner_col, as_index=False)[l6m_bps_col]
        .sum()
        .rename(columns={losing_owner_col: "SF ID", l6m_bps_col: "L6M BPS Lost"})
    )

    # -------------------------
    # 3) Total L6M BPS by rep from accounts_df
    # -------------------------
    acct = accounts_df.copy()
    acct[accounts_owner_col] = acct[accounts_owner_col].fillna("").astype(str).str.strip()
    acct[accounts_l6m_bps_col] = pd.to_numeric(acct[accounts_l6m_bps_col], errors="coerce").fillna(0.0)

    total_by_owner = (
        acct.groupby(accounts_owner_col, as_index=False)[accounts_l6m_bps_col]
        .sum()
        .rename(columns={accounts_owner_col: "SF ID", accounts_l6m_bps_col: "Total L6M BPS"})
    )

    out = lost_by_owner.merge(total_by_owner, on="SF ID", how="left")
    out["Total L6M BPS"] = out["Total L6M BPS"].fillna(0.0)

    # -------------------------
    # 4) % Lost + months mapping table
    # -------------------------
    out["% Lost"] = 0.0
    mask = out["Total L6M BPS"] > 0
    out.loc[mask, "% Lost"] = out.loc[mask, "L6M BPS Lost"] / out.loc[mask, "Total L6M BPS"]

    def months_from_pct(p: float) -> int:
        if p >= 0.50:
            return 5
        if p >= 0.40:
            return 4
        if p >= 0.30:
            return 3
        if p >= 0.20:
            return 2
        if p >= 0.10:
            return 1
        return 0

    out["Months on Cold Market Rates"] = out["% Lost"].map(months_from_pct)

    # -------------------------
    # 5) Filter to active + productive reps in roster_df and attach names
    # -------------------------
    r = roster_df.copy()
    r.columns = r.columns.astype(str).str.strip()
    r[roster_sf_id_col] = r[roster_sf_id_col].fillna("").astype(str).str.strip()

    roster_keep = r

    if roster_status_col in roster_keep.columns:
        roster_keep[roster_status_col] = roster_keep[roster_status_col].fillna("").astype(str).str.strip()
        roster_keep = roster_keep[roster_keep[roster_status_col].str.lower() == "active"]

    if roster_productive_col in roster_keep.columns:
        roster_keep[roster_productive_col] = pd.to_numeric(
            roster_keep[roster_productive_col], errors="coerce"
        ).fillna(0).astype(int)
        roster_keep = roster_keep[roster_keep[roster_productive_col] == 1]

    valid_ids = set(roster_keep[roster_sf_id_col].dropna().astype(str).str.strip().tolist())
    out = out[out["SF ID"].isin(valid_ids)].copy()

    # Name mapping
    name_map = {}
    if roster_name_col in roster_keep.columns:
        tmp = roster_keep[[roster_sf_id_col, roster_name_col]].copy()
        tmp[roster_name_col] = tmp[roster_name_col].fillna("").astype(str).str.strip()
        tmp = tmp[(tmp[roster_sf_id_col] != "") & (tmp[roster_name_col] != "")]
        name_map = dict(zip(tmp[roster_sf_id_col], tmp[roster_name_col]))

    out["Rep"] = out["SF ID"].map(name_map).fillna("")

    # -------------------------
    # 6) Final formatting + save
    # -------------------------
    out = out[
        ["Rep", "SF ID", "L6M BPS Lost", "Total L6M BPS", "% Lost", "Months on Cold Market Rates"]
    ].sort_values(["Months on Cold Market Rates", "% Lost"], ascending=[False, False]).reset_index(drop=True)

    os.makedirs(output_folder, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(output_folder, f"{file_name}_{ts}.csv")
    out.to_csv(path, index=False)

    return out, path