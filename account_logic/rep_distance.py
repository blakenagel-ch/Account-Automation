# account_logic/rep_distance.py

from __future__ import annotations

from typing import Dict, Optional, List, Any, Tuple
import math
import pandas as pd



def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Calculate the distance between two points on Earth using the Haversine formula.
    Returns distance in miles.
    """
    R = 3958.7613  # earth radius in miles
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)

    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def build_zip_distance_lookup(
    rep_lat: float,
    rep_lon: float,
    account_zips: List[str],
    area_designations_df: pd.DataFrame,
) -> Dict[str, float]:
    """
    Returns {zip: distance_miles} for zips that have lat/lon available.
    """
    td = area_designations_df.copy()
    td.columns = td.columns.str.lower().str.strip()

    required = {"zip", "zip_latitude", "zip_longitude"}
    missing = required - set(td.columns)
    if missing:
        raise KeyError(f"territory_designations_df missing columns: {sorted(missing)}")

    td["zip"] = td["zip"].astype(str).str.strip()
    td["zip_latitude"] = pd.to_numeric(td["zip_latitude"], errors="coerce")
    td["zip_longitude"] = pd.to_numeric(td["zip_longitude"], errors="coerce")
    td = td.dropna(subset=["zip_latitude", "zip_longitude"])

    # fast lookup dict: zip -> (lat, lon)
    latlon = dict(zip(td["zip"], zip(td["zip_latitude"], td["zip_longitude"])))

    out: Dict[str, float] = {}
    for z in {str(x).strip() for x in account_zips if str(x).strip()}:
        ll = latlon.get(z)
        if not ll:
            continue
        lat, lon = ll
        out[z] = haversine_miles(rep_lat, rep_lon, float(lat), float(lon))

    return out

