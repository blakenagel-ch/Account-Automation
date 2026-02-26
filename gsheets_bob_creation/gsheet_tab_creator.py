import pandas as pd
import gspread
from google.oauth2 import service_account
from pathlib import Path
from typing import Dict, List, Optional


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

def build_values_with_hyperlinks(df: pd.DataFrame) -> list[list[str]]:
    df2 = df.copy()

    name_col = "Account Name"
    id_col = "Account SF ID"
    base_url = "https://charliehealth.lightning.force.com/lightning/r/Account/"

    if name_col in df2.columns and id_col in df2.columns:
        def mk_link(row):
            acct_id = str(row[id_col]).strip()
            acct_name = str(row[name_col]).replace('"', '""')
            return f'=HYPERLINK("{base_url}{acct_id}/view","{acct_name}")'
        df2[name_col] = df2.apply(mk_link, axis=1)

    # header + rows
    return [df2.columns.tolist()] + df2.astype(str).values.tolist()


def read_assignments_from_sheet(
    ws: gspread.Worksheet,
    account_id_col: str,
    assignment_cols: List[str],
    *,
    require_owner: bool = True,
) -> Dict[str, Dict[str, str]]:
    if assignment_cols is None:
        raise ValueError("assignment_cols is required")
    if account_id_col is None:
        raise ValueError("account_id_col is required")

    values = ws.get_all_values()
    if not values:
        return {}

    headers = values[0]
    if account_id_col not in headers:
        return {}

    account_i = headers.index(account_id_col)
    owner_col = assignment_cols[0]
    bob_col = assignment_cols[1]

    owner_i = headers.index(owner_col) if owner_col in headers else None
    bob_i = headers.index(bob_col) if bob_col in headers else None

    mapping: Dict[str, Dict[str, str]] = {}

    for row in values[1:]:
        if len(row) <= account_i:
            continue

        k = (row[account_i] or "").strip()
        if not k:
            continue

        entry: Dict[str, str] = {}

        if owner_i is not None and len(row) > owner_i:
            v = (row[owner_i] or "").strip()
            if v:
                entry[owner_col] = v

        if bob_i is not None and len(row) > bob_i:
            v = (row[bob_i] or "").strip()
            if v:
                entry[bob_col] = v

        if require_owner and owner_col not in entry:
            continue

        if entry:
            mapping[k] = entry

    return mapping

def apply_assignments_to_df(
    df: pd.DataFrame,
    account_id_col: str,
    assignment_cols: List[str],
    mapping: Dict[str, Dict[str, str]],
) -> pd.DataFrame:
    """
    For each assignment col, fill df[col] from mapping[account_id][col]
    ONLY where df[col] is blank (empty or whitespace).
    """

    #do the general checks
    if df is None or df.empty or not mapping:
        return df
    if not account_id_col:
        raise ValueError("account_id_col is required")
    if not assignment_cols:
        raise ValueError("assignment_cols is required")
    if account_id_col not in df.columns:
        raise ValueError(f"{account_id_col} not found in df columns")

    updated_df = df.copy()

    #print the head
    print(updated_df)

    keys = updated_df[account_id_col].fillna("").astype(str).str.strip(    )

    for col in assignment_cols:
        if col not in updated_df.columns:
            continue
        
        current = updated_df[col].fillna("").astype(str).str.strip()

        # Build a lookup dict once for this column: account_id -> value_for_col
        lookup_for_col = {
            acct_id: (cols.get(col, "") or "").strip()
            for acct_id, cols in mapping.items()
        }

        filled = keys.map(lookup_for_col).fillna("").astype(str).str.strip()

        mask = current.eq("") & filled.ne("")
        updated_df.loc[mask, col] = filled[mask]

    rep_col = "Rep Assignment"
    bob_assign_col = "BoB Assignment"
    cur_owner_col = "Current Account Owner"
    bob_owner_col = "BoB Owner"

    #normalize data
    rep = updated_df[rep_col].fillna("").astype(str).str.strip()
    cur_owner = updated_df[cur_owner_col].fillna("").astype(str).str.strip()
    bob_assign = updated_df[bob_assign_col].fillna("").astype(str).str.strip()
    bob_assign_yes = bob_assign.str.lower().eq("yes")
    bob_owner = updated_df[bob_owner_col].fillna("").astype(str).str.strip()

    # Condition: Rep Assignment is redundant if it equals Current Account Owner
    rep_redundant = rep.ne("") & rep.eq(cur_owner)

    # Condition: BoB Assignment is redundant if it's "Yes" AND BoB Owner == Rep Assignment 
    bob_redundant = (bob_assign_yes & rep.ne("") & bob_owner.eq(rep)) | (~bob_assign_yes & bob_owner.eq(""))

    # If you only want to delete both entries when BOTH conditions are true:
    both_redundant = rep_redundant & bob_redundant
    updated_df.loc[both_redundant, [rep_col, bob_assign_col]] = ""

    

    return updated_df

#declare rest of the formatting functions up here
# -----------------------
# Batch formatting helpers
# -----------------------

def rgb(r: float, g: float, b: float) -> Dict[str, float]:
    return {"red": r, "green": g, "blue": b}


def border(style: str = "SOLID", width: int = 1) -> Dict:
    return {"style": style, "width": width, "color": rgb(0, 0, 0)}


def col_idx(df: pd.DataFrame, name: str) -> Optional[int]:
    try:
        return int(df.columns.get_loc(name))
    except Exception:
        return None

def add_freeze_header_request(requests: List[Dict], *, sheet_id: int, frozen_rows: int = 1) -> None:
    requests.append({
        "updateSheetProperties": {
            "properties": {"sheetId": sheet_id, "gridProperties": {"frozenRowCount": frozen_rows}},
            "fields": "gridProperties.frozenRowCount",
        }
    })


def add_basic_filter_request(requests: List[Dict], *, sheet_id: int, nrows: int, ncols: int) -> None:
    requests.append({
        "setBasicFilter": {
            "filter": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 0,
                    "endRowIndex": nrows,
                    "startColumnIndex": 0,
                    "endColumnIndex": ncols,
                }
            }
        }
    })

def add_validation_request_one_of_range(
    requests: List[Dict],
    *,
    sheet_id: int,
    col_index: int,
    nrows: int,
    a1_range_expr: str,
) -> None:
    requests.append({
        "setDataValidation": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": 1,         # row 2
                "endRowIndex": nrows,
                "startColumnIndex": col_index,
                "endColumnIndex": col_index + 1,
            },
            "rule": {
                "condition": {
                    "type": "ONE_OF_RANGE",
                    "values": [{"userEnteredValue": a1_range_expr}],
                },
                "showCustomUi": True,
                "strict": True,
            }
        }
    })

def add_validation_request_one_of_list(
    requests: List[Dict],
    *,
    sheet_id: int,
    col_index: int,
    nrows: int,
    allowed_values: List[str],
) -> None:
    requests.append({
        "setDataValidation": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": 1,
                "endRowIndex": nrows,
                "startColumnIndex": col_index,
                "endColumnIndex": col_index + 1,
            },
            "rule": {
                "condition": {
                    "type": "ONE_OF_LIST",
                    "values": [{"userEnteredValue": v} for v in allowed_values],
                },
                "showCustomUi": True,
                "strict": True,
            }
        }
    })

def add_thick_header_border_request(requests: List[Dict], *, sheet_id: int, ncols: int) -> None:
    requests.append({
        "updateBorders": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": 0,
                "endRowIndex": 1,
                "startColumnIndex": 0,
                "endColumnIndex": ncols,
            },
            "top": border("SOLID_THICK", 2),
            "bottom": border("SOLID_THICK", 2),
            "left": border("SOLID_THICK", 2),
            "right": border("SOLID_THICK", 2),
        }
    })

def add_vertical_group_outline_request(
    requests: List[Dict],
    *,
    sheet_id: int,
    nrows: int,
    ncols: int,
    start_col: Optional[int],
    end_col_inclusive: Optional[int],
) -> None:
    if start_col is None or end_col_inclusive is None:
        return
    if start_col < 0 or end_col_inclusive < 0:
        return
    if start_col > end_col_inclusive:
        return
    if start_col >= ncols or end_col_inclusive >= ncols:
        return

    requests.append({
        "updateBorders": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": 0,
                "endRowIndex": nrows,
                "startColumnIndex": start_col,
                "endColumnIndex": end_col_inclusive + 1,
            },
            "left": border("SOLID_MEDIUM", 1),
            "right": border("SOLID_MEDIUM", 1),
        }
    })

def add_fill_col_request(
    requests: List[Dict],
    *,
    sheet_id: int,
    nrows: int,
    ncols: int,
    col_index: Optional[int],
    color: Dict[str, float],
) -> None:
    if col_index is None or col_index < 0 or col_index >= ncols:
        return

    requests.append({
        "repeatCell": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": 0,
                "endRowIndex": nrows,
                "startColumnIndex": col_index,
                "endColumnIndex": col_index + 1,
            },
            "cell": {"userEnteredFormat": {"backgroundColor": color}},
            "fields": "userEnteredFormat.backgroundColor",
        }
    })

def add_fill_col_range_request(
    requests: List[Dict],
    *,
    sheet_id: int,
    nrows: int,
    ncols: int,
    start_col: Optional[int],
    end_col_inclusive: Optional[int],
    color: Dict[str, float],
) -> None:
    if start_col is None or end_col_inclusive is None:
        return
    start_col = max(0, start_col)
    end_col_inclusive = min(ncols - 1, end_col_inclusive)
    if start_col > end_col_inclusive:
        return

    requests.append({
        "repeatCell": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": 0,
                "endRowIndex": nrows,
                "startColumnIndex": start_col,
                "endColumnIndex": end_col_inclusive + 1,
            },
            "cell": {"userEnteredFormat": {"backgroundColor": color}},
            "fields": "userEnteredFormat.backgroundColor",
        }
    })

def add_auto_resize_columns_request(requests: List[Dict], *, sheet_id: int, ncols: int) -> None:
    requests.append({
        "autoResizeDimensions": {
            "dimensions": {
                "sheetId": sheet_id,
                "dimension": "COLUMNS",
                "startIndex": 0,
                "endIndex": ncols,
            }
        }
    })

def add_dimension_group_request(
    requests: List[Dict],
    *,
    sheet_id: int,
    start_col: Optional[int],
    end_col_inclusive: Optional[int],
) -> None:
    if start_col is None or end_col_inclusive is None:
        return
    if start_col > end_col_inclusive:
        start_col, end_col_inclusive = end_col_inclusive, start_col

    requests.append({
        "addDimensionGroup": {
            "range": {
                "sheetId": sheet_id,
                "dimension": "COLUMNS",
                "startIndex": start_col,
                "endIndex": end_col_inclusive + 1,  # exclusive
            }
        }
    })


def generate_account_tab(
    *,
    sh: gspread.Spreadsheet,
    title: str,
    df: pd.DataFrame,
    delete_and_recreate: bool = False,
    preserve_assignments: bool = True,
) -> gspread.Worksheet:
    """
    Single values update + single formatting batch_update.
    Procedural, easy to maintain.
    """
    # ---- constants you’ll likely tweak over time ----
    account_id_col = "Account SF ID"
    rep_col = "Rep Assignment"
    bob_col = "BoB Assignment"
    assignment_cols = [rep_col, bob_col]

    rep_dropdown_range = "=Instructions!$B$2:$B"  # list of rep names
    bob_allowed_values = ["Yes"]

    # ---- preserve existing assignments (optional) ----
    assignment_map: Dict[str, Dict[str, str]] = {}
    ws: Optional[gspread.Worksheet] = None

    try:
        ws = sh.worksheet(title)
        if preserve_assignments:
            assignment_map = read_assignments_from_sheet(ws, account_id_col, assignment_cols, require_owner=True)
        if delete_and_recreate:
            sh.del_worksheet(ws)
            ws = None
    except gspread.WorksheetNotFound:
        ws = None

    if preserve_assignments and assignment_map and df is not None and not df.empty:
        df = apply_assignments_to_df(df, account_id_col, assignment_cols, assignment_map)

    if ws is None:
        nrows = max(100, (len(df) + 10) if df is not None else 100)
        ncols = max(10, (len(df.columns) + 5) if df is not None else 10)
        ws = sh.add_worksheet(title=title, rows=nrows, cols=ncols)

    ws.clear()

    if df is None or df.empty:
        ws.update("A1", [[]])
        # Still freeze header row for consistency
        sh.batch_update({"requests": [{"updateSheetProperties": {
            "properties": {"sheetId": ws.id, "gridProperties": {"frozenRowCount": 1}},
            "fields": "gridProperties.frozenRowCount"
        }}]})
        return ws

    # Resize grid (optional, keeps things from truncating)
    try:
        ws.resize(rows=max(100, len(df) + 10), cols=max(10, len(df.columns) + 5))
    except Exception:
        pass

    # ---- ONE write: values + hyperlinks baked in ----
    values = build_values_with_hyperlinks(df)
    ws.update("A1", values, value_input_option="USER_ENTERED")
    
    

    # ---- ONE batch_update: build requests procedurally ----
    sheet_id = ws.id
    nrows = len(df) + 1
    ncols = len(df.columns)
    requests: List[Dict] = []

    # 1) freeze header row
    add_freeze_header_request(requests, sheet_id=sheet_id, frozen_rows=1)

    # 2) add filter
    add_basic_filter_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols)

    # 3) dropdown validations
    rep_i = col_idx(df, rep_col)
    if rep_i is not None:
        add_validation_request_one_of_range(
            requests,
            sheet_id=sheet_id,
            col_index=rep_i,
            nrows=nrows,
            a1_range_expr=rep_dropdown_range,
        )

    bob_i = col_idx(df, bob_col)
    if bob_i is not None:
        add_validation_request_one_of_list(
            requests,
            sheet_id=sheet_id,
            col_index=bob_i,
            nrows=nrows,
            allowed_values=bob_allowed_values,
        )

    # 4) thick border around header
    add_thick_header_border_request(requests, sheet_id=sheet_id, ncols=ncols)

    # 5) vertical group outline borders
    idx_hiring_location = col_idx(df, "Hiring Location")
    # L3M: includes Activities
    idx_l3m_start = col_idx(df, "L3M Opps")
    idx_l3m_end = col_idx(df, "L3M Activities")

    # L6M: includes Activities
    idx_l6m_start = col_idx(df, "L6M Opps")
    idx_l6m_end = col_idx(df, "L6M Activities")

    # L12M: ends at Admits (no Activities)
    idx_l12m_start = col_idx(df, "L12M Opps")
    idx_l12m_end = col_idx(df, "L12M Admits")

    # All-Time: ends at Admits (no Activities)
    idx_all_start = col_idx(df, "All-Time Opps")
    idx_all_end = col_idx(df, "All-Time Admits")
    idx_street = col_idx(df, "Street")
    idx_state = col_idx(df, "State")

    add_vertical_group_outline_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                                      start_col=idx_hiring_location, end_col_inclusive=idx_hiring_location)
    add_vertical_group_outline_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                                      start_col=rep_i, end_col_inclusive=bob_i)
    add_vertical_group_outline_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                                  start_col=idx_l3m_start, end_col_inclusive=idx_l3m_end)
    add_vertical_group_outline_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                                    start_col=idx_l6m_start, end_col_inclusive=idx_l6m_end)
    add_vertical_group_outline_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                                    start_col=idx_l12m_start, end_col_inclusive=idx_l12m_end)
    add_vertical_group_outline_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                                    start_col=idx_all_start, end_col_inclusive=idx_all_end)
    add_vertical_group_outline_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                                      start_col=idx_street, end_col_inclusive=idx_state)

    # 6) fills (colors)
    add_fill_col_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                         col_index=idx_hiring_location, color=rgb(0.96, 0.93, 0.84))  # beige
    add_fill_col_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                         col_index=rep_i, color=rgb(0.90, 0.90, 0.90))          # gray
    add_fill_col_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                         col_index=bob_i, color=rgb(0.90, 0.90, 0.90))          # gray

    add_fill_col_range_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                           start_col=idx_l3m_start, end_col_inclusive=idx_l3m_end,
                           color=rgb(1.0, 0.95, 0.8))  # yellow

    add_fill_col_range_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                            start_col=idx_l6m_start, end_col_inclusive=idx_l6m_end,
                            color=rgb(0.85, 0.93, 0.85))  # green

    add_fill_col_range_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                            start_col=idx_l12m_start, end_col_inclusive=idx_l12m_end,
                            color=rgb(0.85, 0.90, 0.97))  # blue

    add_fill_col_range_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                            start_col=idx_all_start, end_col_inclusive=idx_all_end,
                            color=rgb(0.92, 0.88, 0.97))  # purple

    idx_distance = col_idx(df, "Rep Distance")
    add_fill_col_request(requests, sheet_id=sheet_id, nrows=nrows, ncols=ncols,
                         col_index=idx_distance, color=rgb(0.96, 0.93, 0.00))    # yellow (if exists)

    # 7) resize columns
    # If you want true "fit to data", autoResize is the best you can do.
    add_auto_resize_columns_request(requests, sheet_id=sheet_id, ncols=ncols)

    # Optional: if you prefer a consistent width instead of autoResize, comment the above and use this:
    # add_set_all_columns_width_request(requests, sheet_id=sheet_id, ncols=ncols, pixel_size=180)

    # 8) column groups
    prev_owner_i = col_idx(df, "Previous Owner")
    add_dimension_group_request(requests, sheet_id=sheet_id, start_col=prev_owner_i, end_col_inclusive=prev_owner_i)


    add_dimension_group_request(
        requests,
        sheet_id=sheet_id,
        start_col=col_idx(df, "L6M Opps"),
        end_col_inclusive=col_idx(df, "All-Time Admits"),
    )

    # add_dimension_group_request(
    #     requests,
    #     sheet_id=sheet_id,
    #     start_col=col_idx(df, "L12M Opps"),
    #     end_col_inclusive=col_idx(df, "L12M Admits"),
    # )
    # add_dimension_group_request(
    #     requests,
    #     sheet_id=sheet_id,
    #     start_col=col_idx(df, "All-Time Opps"),
    #     end_col_inclusive=col_idx(df, "All-Time Admits"),
    # )
    add_dimension_group_request(
        requests,
        sheet_id=sheet_id,
        start_col=col_idx(df, "Active Owner"),
        end_col_inclusive=col_idx(df, "Owner SF ID"),
    )

    # ---- ONE call ----
    sh.batch_update({"requests": requests})

    return ws
    



