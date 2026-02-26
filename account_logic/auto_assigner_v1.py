import pandas as pd
import streamlit as st
import numpy as np
from typing import Dict, List, Tuple

from account_logic.rep_distance import build_zip_distance_lookup


#INN Ratios
STATE_INN_LOOKUP = {
    "Alabama": 0,
    "Alaska": .30,
    "Arizona": .96,
    "Arkansas": 0,
    "California": .52,
    "Colorado": .84,
    "Connecticut": 0,
    "Delaware": .84,
    "District of Columbia": 0,
    "Florida": .80,
    "Foreign": 0,
    "Georgia": .56,
    "Hawaii": .03,
    "Idaho": .61,
    "Illinois": .60,
    "Indiana": .10,
    "Iowa": .33,
    "Kansas": .20,
    "Kentucky": .50,
    "Louisiana": 0,
    "Maine": 0,
    "Maryland": .93,
    "Massachusetts": .59,
    "Michigan": .62,
    "Minnesota": .50,
    "Mississippi": .05,
    "Missouri": .59,
    "Montana": .87,
    "Nebraska": .56,
    "Nevada": 69,
    "New Hampshire": .84,
    "New Jersey": .76,
    "New Mexico": .87,
    "New York": .76,
    "North Carolina": .53,
    "North Dakota": 74,
    "Ohio": .92,
    "Oklahoma": .10,
    "Oregon": .88,
    "Pennsylvania": .68,
    "Puerto Rico": 0,
    "Rhode Island": .03,
    "South Carolina": .49,
    "South Dakota": 0,
    "Tennessee": .64,
    "Texas": .78,
    "Utah": .83,
    "Vermont": .45,
    "Virginia": .71,
    "Washington": .89,
    "West Virginia": 0,
    "Wisconsin": .53,
    "Wyoming": .55
}

ACCOUNT_TYPE_TO_SCORE = { 
    "Hospital": 10, 
    "Treatment Program": 7, 
    "Outpatient Practice": 7,  
    "PCP": 7,
    "School": 5,
    "Other": 4,
    #null : 3
}




# Expected Referrals = 𝛴 (Actions * Account Yield Score)
# Account Yield Score = Potential * Responsiveness * Accessibility
# Potential = w1*(Account Type Score) + w2*(Historical Opps/Bps/Admits) + w3*(In Network Lives of Hiring Location)
# Historical Opps/Bps/Admits = α * L6M Opps + (1 - α) * All time Opps; α = .7
# Responsiveness = Historical Opps / (Historical Actions + Ɛ)
# Accessibility = 1 / (1 + Travel Time)

#accounts columns: 
ACCOUNT_DF_COLUMNS = [
    "account_owner_id",
    "account_owner",
    "bob_owner",
    "salesforce_account_id",
    "account_name",
    "billing_street",
    "billing_city",
    "old_state",
    "zip",
    "account_owner_is_active",
    "account_type",
    "account_subtype",
    "auto_tier_account",
    "rep_tier_account",
    "ultimate_parent_account",
    "ultimate_parent_account_id",
    "previous_owner",
    "num_active_direct_contacts",
    "total_opps_all_time",
    "total_bps_all_time",
    "total_admits_all_time",
    "total_dated_opps",
    "total_dated_bps",
    "total_dated_admits",
    "total_secondary_dated_opps",
    "total_secondary_dated_bps",
    "total_secondary_dated_admits",
    "total_activities_all_time",
    "total_dated_activities",
    "total_secondary_dated_activities"
]

#Script that takes in a datafram with all the accounts in a certain area
#Calculates Account Potential & Responsiveness but not accessibility for every account
def calculate_account_yeild_score(accounts: pd.DataFrame) -> pd.DataFrame:
    
    if accounts is None or accounts.empty:
        raise ValueError("accounts dataframe is empty")

    # fill empty hiring locations with county
    mask_empty = accounts["Hiring Location"].isna() | (accounts["Hiring Location"].astype(str).str.strip() == "")
    accounts.loc[mask_empty, "Hiring Location"] = accounts.loc[mask_empty, "County"]

    # get unique hiring locations and read in territory designations
    hiring_locations = accounts["Hiring Location"].dropna().unique()
    territory_designations = pd.read_csv("area_designations/area_designations.csv")

    # fill empty hiring locations with county in territory designations
    mask_empty = territory_designations["hiring_location"].isna() | (
        territory_designations["hiring_location"].astype(str).str.strip() == ""
    )
    territory_designations.loc[mask_empty, "hiring_location"] = territory_designations.loc[mask_empty, "county"]

    # keep only the hiring locations we care about
    territory_designations = territory_designations[
        territory_designations["hiring_location"].isin(hiring_locations)
    ].copy()

    # ratio per row (default to 1.0 if missing)
    territory_designations["state_ratio"] = territory_designations["state"].map(STATE_INN_LOOKUP).fillna(1.0)

    # adjusted population contribution per row
    territory_designations["adj_zip_population"] = territory_designations["zip_population"] * territory_designations["state_ratio"]

    # lookup table: hiring_location -> in_network_population
    hiring_location_lookup = (
        territory_designations.groupby("hiring_location", as_index=False)["adj_zip_population"]
        .sum()
        .rename(columns={"adj_zip_population": "in_network_population"})
    )

    # optional dict
    hiring_location_to_pop = dict(
        zip(hiring_location_lookup["hiring_location"], hiring_location_lookup["in_network_population"])
    )

    recency_weight = .7
    account_type_weight = .25
    historical_opps_weight = .4
    in_network_lives_weight = .35

    #calculate type score
    accounts["account_type_score"] = accounts["Type"].map(ACCOUNT_TYPE_TO_SCORE)
    #calculate historical opps score
    accounts["historical_opps_score"] = accounts["L6M Opps"] * recency_weight + accounts["All-Time Opps"] * (1-recency_weight)
    #calculate INN score
    accounts["in_network_lives_score"] = accounts["Hiring Location"].map(hiring_location_to_pop)
    #calcualte responsiveness score
    accounts["account_responsiveness"] = accounts["L6M Opps"] / (accounts["L6M Activities"] + .5)

    #calculate score before rep location added in
    accounts["potential_score"] = accounts["account_type_score"] * account_type_weight + accounts["historical_opps_score"] * historical_opps_weight + accounts["in_network_lives_score"] * in_network_lives_weight


    return accounts


def automate_region_assignments(
    accounts: pd.DataFrame,
    region_roster: pd.DataFrame,
    region_name: str,
    max_accounts_per_rep: int = 100,
    rep_candidate_pool: int = 200,
    total_activities_per_rep: int = 400,
    min_activities_per_account: int = 3,
    max_activities_per_account: int = 5,
    potential_weight: float = 0.4,
    responsiveness_weight: float = 0.3,
    accessibility_weight: float = 0.3,
    accessibility_scale_miles: float = 25.0,
) -> pd.DataFrame:

    # -----------------------------
    # 1) Filter region + roster
    # -----------------------------
    orm_roster = region_roster[(region_roster["title_clean"] != "TAD") & (region_roster["zip_lat"] != "")].copy()
    region_accounts = accounts[accounts["Region"] == region_name].copy()

    # Territory designations needed by your ZIP distance function
    territory_designations = pd.read_csv("area_designations/area_designations.csv")

    # -----------------------------
    # 2) Compute base account scores
    #    (This should add/contain: potential_score, account_responsiveness)
    # -----------------------------
    df = calculate_account_yeild_score(region_accounts)

    # Defensive: ensure required columns exist
    required_cols = ["Account SF ID", "Owner SF ID", "Availability", "ZIP", "potential_score", "account_responsiveness"]
    missing = [c for c in required_cols if c not in df.columns]
    if missing:
        raise ValueError(f"Missing required columns after calculate_account_yeild_score(): {missing}")

    # -----------------------------
    # 3) Lock Top 55 accounts
    #    - Availability contains "Top 55 Account" -> locked
    #    - locked accounts stay with their current owner ("Owner SF ID")
    # -----------------------------
    df["is_top55"] = df["Availability"].astype(str).str.contains("Top 55 Account", case=False, na=False)

    locked_df = df[df["is_top55"]].copy()
    # Map: rep_id -> set(accounts)
    locked_by_rep = locked_df.groupby("Owner SF ID")["Account SF ID"].apply(set).to_dict()
    locked_accounts_set = set(locked_df["Account SF ID"].tolist())

    # Accounts eligible to be reassigned
    open_pool = df[~df["Account SF ID"].isin(locked_accounts_set)].copy()

    # -----------------------------
    # 4) Rep capacity (open slots)
    #    Each rep can have max_accounts_per_rep total accounts including locked.
    # -----------------------------
    rep_ids = orm_roster["sf_id"].tolist()
    rep_slots = {
        rep_id: max(0, max_accounts_per_rep - len(locked_by_rep.get(rep_id, set())))
        for rep_id in rep_ids
    }

    # -----------------------------
    # 5) Build candidate "edges" (account, rep, score)
    #    For each rep, score all open accounts, keep top rep_candidate_pool.
    #    This is what enables global conflict resolution.
    # -----------------------------
    edges_list = []

    # Precompute normalization ranges once (MVP approach)
    # This keeps weights stable across reps. (Accessibility will be rep-specific.)
    pot = pd.to_numeric(open_pool["potential_score"], errors="coerce")
    resp = pd.to_numeric(open_pool["account_responsiveness"], errors="coerce")

    pot_min, pot_max = pot.min(), pot.max()
    resp_min, resp_max = resp.min(), resp.max()

    def norm(val, vmin, vmax):
        if pd.isna(val) or pd.isna(vmin) or pd.isna(vmax) or vmax == vmin:
            return 0.0
        return float((val - vmin) / (vmax - vmin))

    for _, rep in orm_roster.iterrows():
        rep_id = rep["sf_id"]
        rep_name = rep["name"]

        # If rep has no open slots, we can skip scoring open pool for them
        if rep_slots.get(rep_id, 0) <= 0:
            continue

        rep_lat = pd.to_numeric(rep["zip_lat"], errors="coerce")
        rep_long = pd.to_numeric(rep["zip_long"], errors="coerce")
        if pd.isna(rep_lat) or pd.isna(rep_long):
            raise ValueError(f"rep lat/long are required for rep_id={rep_id}")

        # Build ZIP -> miles lookup for this rep
        account_zips = open_pool["ZIP"].astype(str).str.strip().unique().tolist()
        zip_distance_lookup = build_zip_distance_lookup(float(rep_lat), float(rep_long), account_zips, territory_designations)

        # Create a rep-specific scored view of the open pool
        rep_view = open_pool[["Account SF ID", "ZIP", "potential_score", "account_responsiveness"]].copy()

        # Map zip to miles (numeric). If missing, miles -> NaN
        rep_view["rep_miles"] = rep_view["ZIP"].astype(str).str.strip().map(lambda z: zip_distance_lookup.get(z, np.nan))
        rep_view["rep_miles"] = pd.to_numeric(rep_view["rep_miles"], errors="coerce")

        # Accessibility score: higher is better, bounded 0..1
        # 0 mi -> 1.0, scale_miles -> 0.5, 2*scale -> 0.33
        rep_view["accessibility_score"] = 1.0 / (1.0 + (rep_view["rep_miles"] / accessibility_scale_miles))

        # Normalize potential and responsiveness (0..1-ish) so weights behave
        rep_view["potential_n"] = rep_view["potential_score"].apply(lambda x: norm(x, pot_min, pot_max))
        rep_view["responsiveness_n"] = rep_view["account_responsiveness"].apply(lambda x: norm(x, resp_min, resp_max))

        # Normalize accessibility within this rep view (so far accounts don’t dominate scales)
        acc = pd.to_numeric(rep_view["accessibility_score"], errors="coerce")
        acc_min, acc_max = acc.min(), acc.max()
        rep_view["accessibility_n"] = rep_view["accessibility_score"].apply(lambda x: norm(x, acc_min, acc_max))

        # Yield score (higher is better)
        rep_view["account_yield_score"] = (
            potential_weight * rep_view["potential_n"]
            + responsiveness_weight * rep_view["responsiveness_n"]
            + accessibility_weight * rep_view["accessibility_n"]
        )

        # Keep only the top N candidate accounts for this rep
        rep_candidates = rep_view.sort_values("account_yield_score", ascending=False).head(rep_candidate_pool).copy()
        rep_candidates["rep_id"] = rep_id
        rep_candidates["rep_name"] = rep_name

        edges_list.append(rep_candidates[["Account SF ID", "rep_id", "rep_name", "account_yield_score"]])

    if not edges_list:
        # If no candidates (e.g., all reps are full), return locked accounts only with baseline activity allocation
        # (This is rare, but avoids crashing.)
        out = []
        for rep_id in rep_ids:
            locked_accts = list(locked_by_rep.get(rep_id, set()))
            if not locked_accts:
                continue
            rep_rows = pd.DataFrame({"rep_id": rep_id, "Account SF ID": locked_accts})
            rep_rows["locked"] = True
            rep_rows["account_yield_score"] = 0.0
            rep_rows["activities"] = min_activities_per_account
            rep_rows["expected_referrals_proxy"] = 0.0
            out.append(rep_rows)
        return pd.concat(out, ignore_index=True) if out else pd.DataFrame()

    # Combine all rep candidate edges into one global table and sort descending by score
    edges = pd.concat(edges_list, ignore_index=True).sort_values("account_yield_score", ascending=False)

    # -----------------------------
    # 6) Global greedy conflict resolution
    #    Each account can only be assigned once. Each rep has limited open slots.
    # -----------------------------
    assigned_accounts = set()
    open_assignments_by_rep = {rep_id: [] for rep_id in rep_ids}

    for row in edges.itertuples(index=False):
        acct_id = getattr(row, "Account SF ID")
        rep_id = row.rep_id
        score = float(row.account_yield_score)

        if acct_id in assigned_accounts:
            continue
        if rep_slots.get(rep_id, 0) <= 0:
            continue

        assigned_accounts.add(acct_id)
        open_assignments_by_rep[rep_id].append((acct_id, score))
        rep_slots[rep_id] -= 1

    # -----------------------------
    # 7) Build final account list per rep (locked + open), capped at max_accounts_per_rep
    #    Then recompute rep-specific yield scores for final accounts (including locked),
    #    and allocate activities (min/max).
    # -----------------------------
    output_rows = []

    for _, rep in orm_roster.iterrows():
        rep_id = rep["sf_id"]
        rep_name = rep["name"]
        rep_lat = pd.to_numeric(rep["zip_lat"], errors="coerce")
        rep_long = pd.to_numeric(rep["zip_long"], errors="coerce")
        if pd.isna(rep_lat) or pd.isna(rep_long):
            raise ValueError(f"rep lat/long are required for rep_id={rep_id}")

        locked_accts = list(locked_by_rep.get(rep_id, set()))
        open_accts = [acct for acct, _ in open_assignments_by_rep.get(rep_id, [])]
        final_accts = (locked_accts + open_accts)[:max_accounts_per_rep]

        if not final_accts:
            continue

        # Pull final accounts
        rep_final = df[df["Account SF ID"].isin(final_accts)][
            ["Account SF ID", "ZIP", "potential_score", "account_responsiveness", "Owner SF ID", "Availability"]
        ].copy()

        # Recompute rep-specific distance/accessibility for these accounts
        final_zips = rep_final["ZIP"].astype(str).str.strip().unique().tolist()
        zip_distance_lookup = build_zip_distance_lookup(float(rep_lat), float(rep_long), final_zips, territory_designations)

        rep_final["rep_miles"] = rep_final["ZIP"].astype(str).str.strip().map(lambda z: zip_distance_lookup.get(z, np.nan))
        rep_final["rep_miles"] = pd.to_numeric(rep_final["rep_miles"], errors="coerce")
        rep_final["accessibility_score"] = 1.0 / (1.0 + (rep_final["rep_miles"] / accessibility_scale_miles))

        # Normalize components (same potential/resp ranges as before; accessibility normalized within rep final list)
        rep_final["potential_n"] = rep_final["potential_score"].apply(lambda x: norm(x, pot_min, pot_max))
        rep_final["responsiveness_n"] = rep_final["account_responsiveness"].apply(lambda x: norm(x, resp_min, resp_max))

        acc = pd.to_numeric(rep_final["accessibility_score"], errors="coerce")
        acc_min, acc_max = acc.min(), acc.max()
        rep_final["accessibility_n"] = rep_final["accessibility_score"].apply(lambda x: norm(x, acc_min, acc_max))

        rep_final["account_yield_score"] = (
            potential_weight * rep_final["potential_n"]
            + responsiveness_weight * rep_final["responsiveness_n"]
            + accessibility_weight * rep_final["accessibility_n"]
        )

        # Mark locked
        rep_final["locked"] = rep_final["Availability"].astype(str).str.contains("Top 55 Account", case=False, na=False)

        # -----------------------------
        # Allocate activities to maximize sum(activities * yield_score)
        # with min/max bounds and total activities budget.
        # With linear objective, best is to give extra to highest yield accounts until max reached.
        # -----------------------------
        rep_final = rep_final.sort_values("account_yield_score", ascending=False).reset_index(drop=True)

        n = len(rep_final)
        rep_final["activities"] = min_activities_per_account
        remaining = total_activities_per_rep - n * min_activities_per_account
        if remaining < 0:
            raise ValueError(
                f"Rep {rep_id} has {n} accounts, needs {n*min_activities_per_account} min activities, "
                f"but only has {total_activities_per_rep}."
            )

        # Greedy: add 1 activity at a time to top accounts until max is hit
        i = 0
        while remaining > 0:
            if i >= n:
                i = 0
            if rep_final.loc[i, "activities"] < max_activities_per_account:
                rep_final.loc[i, "activities"] += 1
                remaining -= 1
            i += 1

            # If everyone is maxed, break (shouldn't happen with your current numbers)
            if (rep_final["activities"] >= max_activities_per_account).all():
                break

        rep_final["expected_referrals_proxy"] = rep_final["activities"] * rep_final["account_yield_score"]

        # Attach rep identity
        rep_final["rep_id"] = rep_id
        rep_final["rep_name"] = rep_name

        output_rows.append(rep_final)

    result = pd.concat(output_rows, ignore_index=True)

    # Final tidy ordering for readability
    result = result.sort_values(["rep_id", "locked", "account_yield_score"], ascending=[True, False, False]).reset_index(drop=True)
    #rename rep_name to gs_assigned_rep
    result = result.rename(columns={"rep_name": "gs_assigned_rep"})
    return result