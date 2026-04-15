# gsheets_bob_creation/region_publisher.py

from __future__ import annotations

import time
import re
import pandas as pd
import math

from .gsheet_tab_creator import get_gspread_client, generate_account_tab
from account_logic.rep_distance import build_zip_distance_lookup
from gsheet_ids import REGION_TO_SHEET_ID

MAX_RETRIES = 8

def region_in_covering(col: pd.Series, region: str) -> pd.Series:
    s = col.fillna("").astype(str).str.strip()
    token = re.escape(region.strip())
    return s.eq(region) | s.str.contains(
        rf"(?:^|\|){token}(?:\||$)",
        regex=True
    )


def safe_upload_tab(sh, title: str, df: pd.DataFrame):
    # exponential backoff with jitter
    for i in range(MAX_RETRIES):
        try:
            generate_account_tab(sh=sh, title=title, df=df, delete_and_recreate=True)
            break
        except Exception as e:
            delay = (30 * i)
            print(f"Error uploading tab {title}: {e}. Sleeping for {delay} seconds...")
            time.sleep(delay)
    print(f"Tab {title} uploaded successfully")

def publish_all_regions(
    *,
    accounts_view,
    roster_df,
    selected_regions,
    update_type
) -> None:
    if accounts_view is None or accounts_view.empty:
        print("[PUBLISH][WARN] accounts_view empty; nothing to publish.")
        return

    if roster_df is None or roster_df.empty:
        raise ValueError("hierarchy_df is empty; cannot publish per-region tabs.")

    df = accounts_view.copy()

    client = get_gspread_client()

    for region in selected_regions:
        sheet_id = REGION_TO_SHEET_ID[region]

        print(f"[PUBLISH] Updating region: {region}")
        sh = client.open_by_key(sheet_id)

        # -----------------------
        # TAB 1: All Accounts In Region
        # -----------------------

        if region == "All Regions":
            num_chunks = 3
            chunk_size = math.ceil(len(df) / num_chunks) if len(df) else 1

            for i in range(num_chunks):
                chunk = df.iloc[i * chunk_size:(i + 1) * chunk_size].copy()
                if not chunk.empty:
                    safe_upload_tab(
                        sh=sh,
                        title=f"All Accounts In Region {i+1}",
                        df=chunk
                    )
            return

        in_region_mask = region_in_covering(df["Region"], region)
        region_accounts = df[in_region_mask].copy()
        safe_upload_tab(sh=sh, title="All Accounts In Region", df=region_accounts)

        # -----------------------
        # TAB 2: Rep Accounts Not in Region
        # -----------------------
        #get reps in the region
        region_reps = roster_df[roster_df["region"] == region]
        
        region_sf_ids = (
            region_reps["sf_id"]
            .dropna()
            .astype(str)
            .str.strip()
            .unique()
            .tolist()
        )

        in_region_mask = region_in_covering(df["Region"], region)

        region_accounts = df[in_region_mask].copy()

        accounts_not_in_region = df[(~in_region_mask) & (df["Owner SF ID"].isin(region_sf_ids))].copy()
        #upload accounts not in region tab
        safe_upload_tab(sh=sh, title="Rep Accounts Not in Region", df=accounts_not_in_region)

        if update_type == "Accounts and Reps":
            prod = pd.to_numeric(region_reps["productive_status"], errors="coerce").fillna(0).astype(int)
            status = region_reps["status"].astype(str).str.strip()
            productive_active_reps = region_reps[(prod == 1) & (status == "Active")]
            print(f"[PUBLISH] Updating productive active reps for region: {region} with reps: {productive_active_reps['name'].tolist()}")
            #load the area designations
            area_designations = pd.read_csv("area_designations/area_designations_v2.csv")
            for _, rep in productive_active_reps.iterrows():
                rep_lat = pd.to_numeric(rep["zip_lat"], errors="coerce")
                rep_long = pd.to_numeric(rep["zip_long"], errors="coerce")
                rep_id = rep["sf_id"]
                rep_name = rep["name"]
                rep_accounts = df[(df["Owner SF ID"] == rep_id)].copy()


                if pd.notna(rep_lat) and pd.notna(rep_long) and not rep_accounts.empty:
                    accounts_zips = rep_accounts["ZIP"].unique().tolist()
                    zip_distance_lookup = build_zip_distance_lookup(rep_lat, rep_long, accounts_zips, area_designations)
                    # Map distances, defaulting to empty string for ZIPs without lat/lon
                    rep_accounts["Rep Distance"] = rep_accounts["ZIP"].map(lambda z: zip_distance_lookup.get(str(z).strip(), "")).fillna("")
            
                # Only generate tab if there are accounts
                if not rep_accounts.empty:
                    safe_upload_tab(sh=sh, title=_safe_sheet_title(rep_name), df=rep_accounts)
        
        print(f"[PUBLISH] Updated region: {region}")


def _safe_sheet_title(title: str, *, max_len: int = 100) -> str:
    """
    Google Sheets tab constraints:
      - max 100 chars
      - cannot contain: : \\ / ? * [ ]
      - cannot be empty
    """
    t = (title or "").strip()
    t = re.sub(r"[:\\/?*\[\]]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        t = "Untitled"
    return t[:max_len]
