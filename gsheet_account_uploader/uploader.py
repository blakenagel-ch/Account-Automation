from __future__ import annotations

from pathlib import Path
from typing import Dict

import pandas as pd
from google.oauth2 import service_account
import gspread

def get_gspread_client(
    creds_path: str = "credentials/google_api_key.json",
) -> gspread.Client:
    creds_file = Path(creds_path)
    if not creds_file.exists():
        raise FileNotFoundError(f"Google service account json not found: {creds_file.resolve()}")

    scope = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]

    creds = service_account.Credentials.from_service_account_file(
        str(creds_file),
        scopes=scope,
    )

    return gspread.authorize(creds)

def _read_rep_lookup_from_instructions_ws(
    ws: gspread.Worksheet,
    *,
    start_cell: str = "B1",
    end_cell: str = "E21",
) -> pd.DataFrame:
    values = ws.get(f"{start_cell}:{end_cell}")
    if not values or len(values) < 2:
        return pd.DataFrame()

    headers = [str(h).strip() for h in values[0]]
    rows = values[1:]

    # Pad/truncate each row to match headers length
    n = len(headers)
    fixed_rows = [(r + [""] * n)[:n] for r in rows]

    df = pd.DataFrame(fixed_rows, columns=headers)

    # Normalize key fields
    df.columns = df.columns.astype(str).str.strip()
    if "Rep Names" in df.columns:
        df["Rep Names"] = df["Rep Names"].fillna("").astype(str).str.strip()
        df = df[df["Rep Names"] != ""]
    if "SF IDs" in df.columns:
        df["SF IDs"] = df["SF IDs"].fillna("").astype(str).str.strip()

    return df.reset_index(drop=True)

def spreadsheet_tabs_to_dfs(
    sh: gspread.Spreadsheet,
) -> Dict[str, object]:

    tab_dfs: Dict[str, pd.DataFrame] = {}
    instructions_df = pd.DataFrame()

    for ws in sh.worksheets():
        tab_name = ws.title

        if tab_name.strip().lower() == "instructions":
            instructions_df = _read_rep_lookup_from_instructions_ws(ws)
            continue


        values = ws.get_all_values()
        if not values:
            tab_dfs[tab_name] = pd.DataFrame()
            continue

        headers = values[0]
        rows = values[1:] if len(values) > 1 else []

        df = pd.DataFrame(rows, columns=headers)
        tab_dfs[tab_name] = df

    return {"tabs": tab_dfs, "instructions": instructions_df}

from typing import Dict
import pandas as pd

def summarize_assignment_tabs(
    sheet_data: Dict[str, object],
    *,
    rep_name_col: str = "Rep Names",
    rep_sf_id_col: str = "SF IDs",
) -> Dict[str, pd.DataFrame]:
    """
    sheet_data is expected to be:
      {
        "tabs": Dict[str, pd.DataFrame],
        "instructions": pd.DataFrame
      }

    Returns:
      { tab_name: summarized_df }
    """

    BASE_COLS = [
        "Account Name",
        "Current Account Owner",
        "Rep Assignment",
        "BoB Assignment",
        "L6M BPS",
        "Account SF ID",
        "Owner SF ID",
    ]

    # We want this in output no matter what, sourced from either column
    AVAILABILITY_OUT_COL = "Availability"
    AVAILABILITY_ALIASES = ["Availability", "Off Limits"]

    tabs: Dict[str, pd.DataFrame] = sheet_data.get("tabs", {})  # type: ignore
    instructions_df: pd.DataFrame = sheet_data.get("instructions", pd.DataFrame())  # type: ignore

    # ---- build rep name -> sf id mapping from instructions ----
    rep_map: Dict[str, str] = {}
    if instructions_df is not None and not instructions_df.empty:
        tmp = instructions_df.copy()
        tmp.columns = tmp.columns.astype(str).str.strip()

        # allow SF ID or SF IDs
        if rep_sf_id_col not in tmp.columns:
            if "SF ID" in tmp.columns:
                rep_sf_id_col = "SF ID"
            elif "SF IDs" in tmp.columns:
                rep_sf_id_col = "SF IDs"

        if rep_name_col in tmp.columns and rep_sf_id_col in tmp.columns:
            tmp[rep_name_col] = tmp[rep_name_col].fillna("").astype(str).str.strip()
            tmp[rep_sf_id_col] = tmp[rep_sf_id_col].fillna("").astype(str).str.strip()
            tmp = tmp[(tmp[rep_name_col] != "") & (tmp[rep_sf_id_col] != "")]
            rep_map = dict(zip(tmp[rep_name_col], tmp[rep_sf_id_col]))

    summarized: Dict[str, pd.DataFrame] = {}

    for tab_name, df in tabs.items():
        if df is None or df.empty:
            continue

        df2 = df.copy()
        df2.columns = df2.columns.astype(str).str.strip()

        # Find availability source column
        availability_src = None
        for c in AVAILABILITY_ALIASES:
            if c in df2.columns:
                availability_src = c
                break

        # Build the columns we will keep from this tab
        cols_present = [c for c in BASE_COLS if c in df2.columns]

        # Include availability column (as canonical "Availability") if found
        if availability_src is not None:
            cols_present.append(availability_src)

        if not cols_present:
            continue

        out = df2[cols_present].copy()

        # Normalize strings
        for c in out.columns:
            out[c] = out[c].fillna("").astype(str).str.strip()

        # Canonicalize availability column name
        if availability_src is not None and availability_src != AVAILABILITY_OUT_COL:
            out = out.rename(columns={availability_src: AVAILABILITY_OUT_COL})

        # Ensure Availability exists even if missing in this tab (optional)
        if AVAILABILITY_OUT_COL not in out.columns:
            out[AVAILABILITY_OUT_COL] = ""

        # Drop rows where Rep Assignment is blank
        if "Rep Assignment" not in out.columns:
            continue
        out = out[out["Rep Assignment"] != ""]

        if out.empty:
            continue

        # Add mapped SF ID
        out["rep_assigned_sf_id"] = (
            out["Rep Assignment"].map(rep_map).fillna("").astype(str).str.strip()
        )

        summarized[tab_name] = out.reset_index(drop=True)

    return summarized


def get_assignment_summary(
    *,
    sheet_id: str,
    exclude_tabs: list[str] | None = None,
) -> Dict[str, pd.DataFrame]:
    """
    Given a Google Sheet ID, return a dict of DataFrames keyed by tab name.
    """
    if not sheet_id:
        raise ValueError("sheet_id is required")

    client = get_gspread_client()
    sh = client.open_by_key(sheet_id)

    tabs_dfs_and_instructions = spreadsheet_tabs_to_dfs(
        sh,
    )

    summarized = summarize_assignment_tabs(tabs_dfs_and_instructions)

    return summarized

