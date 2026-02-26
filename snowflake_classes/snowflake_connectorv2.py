import snowflake.connector
import pandas as pd
import os
import json
import hashlib
from datetime import datetime
from pathlib import Path
from credentials.snowflake_config import get_snowflake_connection_params


def get_connection():
    #create snowflake connection
    return snowflake.connector.connect(**get_snowflake_connection_params())


def query_to_df(query: str) -> pd.DataFrame:
    #makes a snowflake query and then turns it into a dataframe
    conn = get_connection()
    
    cursor = conn.cursor()
    try:
        cursor.execute(query)
        columns = [col[0] for col in cursor.description]
        rows = cursor.fetchall()
        result = pd.DataFrame(rows, columns=columns)
        cursor.close()
        conn.close()
        return result
    except Exception as e:
        print(f"[QUERY][ERROR] Error querying snowflake err={e}")
        raise e
        

def enrich_raw_accounts(raw_accounts: pd.DataFrame) -> pd.DataFrame:
        #just reformat raw accounts
        if raw_accounts is None or raw_accounts.empty:
            return pd.DataFrame()

        df = raw_accounts.copy()
        df.columns = df.columns.str.lower()

        # Rename state to old_state to avoid SF bad data
        if "state" in df.columns:
            df.rename(columns={"state": "old_state"}, inplace=True)

        # Normalize account ZIPs to 5-digit string
        df["zip"] = (
            df["zip"]
            .astype(str)
            .str.extract(r"(\d+)", expand=False)
            .fillna("00000")
            .str[-5:]
            .str.zfill(5)
        )

        return df

def enrich_territory_designations(accounts_df: pd.DataFrame, territory_designations: pd.DataFrame) -> pd.DataFrame:

    ztd = territory_designations.copy()
    ztd.columns = ztd.columns.str.lower()

    # Normalize zip column in territory_designations to match accounts_df format (5-digit string)
    if "zip" in ztd.columns:
        ztd["zip"] = (
            ztd["zip"]
            .astype(str)
            .str.extract(r"(\d+)", expand=False)
            .fillna("00000")
            .str[-5:]
            .str.zfill(5)
        )
    
    # Ensure accounts_df zip is also normalized (in case it wasn't already)
    if "zip" in accounts_df.columns:
        accounts_df = accounts_df.copy()
        accounts_df["zip"] = (
            accounts_df["zip"]
            .astype(str)
            .str.extract(r"(\d+)", expand=False)
            .fillna("00000")
            .str[-5:]
            .str.zfill(5)
        )

    # Columns to bring over from designations (only those that exist)
    zip_meta_cols = [
        "zip",
        "zip_population",
        "county",
        "county_fips",
        "super_region",
        "regions_covering",
        "state",
        "cbsa_code",
        "metro_division_code",
        "csa_code",
        "cbsa_title",
        "area_designation_type",
        "metro_division_title",
        "csa_title",
        "zip_latitude",
        "zip_longitude",
        "hiring_location",
    ]
    zip_meta_cols = [c for c in zip_meta_cols if c in ztd.columns]

    merged = accounts_df.merge(
        ztd[zip_meta_cols],
        how="left",
        on="zip",
        suffixes=("", "_ztd"),
    )

    merged["county_fips"] = (
        merged["county_fips"]
        .astype(str)
        .str.replace(r"\.0$", "", regex=True)
        .str.zfill(5)
    )

    return merged

def _cache_account_path(today_str: str) -> Path:
    cache_folder = Path("cached_data")
    cache_folder.mkdir(parents=True, exist_ok=True)
    return cache_folder / f"sf_accounts_{today_str}.csv"

def fetch_cache() -> pd.DataFrame:
    today_str = datetime.now().strftime("%Y-%m-%d")
    #fetch accounts if they exist in the cache
    enriched_csv = _cache_account_path(today_str)
    try:
        territory_designations = pd.read_csv("area_designations/area_designations_v2.csv")
        #fetch territory designations if they exist in the cache
        # Note: regions_covering is pipe-delimited (e.g., "PNW|Southwest")
        # Split with .str.split("|") when accessing multiple regions
    except Exception as e:
        print(f"[CACHE][WARN] Territory designations error err={e}")
        raise FileNotFoundError(f"[CACHE][WARN] Territory designations not found fatal error, please run the territory mapping workflow first")

    if enriched_csv.exists():
        #if accounts in cache enrich them with territory designations
        accounts_df = pd.read_csv(enriched_csv)
        area_enriched = enrich_territory_designations(accounts_df, territory_designations)
        return area_enriched

    # Build cache (single daily national pull) *connects to snowflake and pulls all accounts
    raw_df = query_all_accounts_national()
    #reformat cols
    enriched_df = enrich_raw_accounts(raw_df)
    #save to cache
    enriched_df.to_csv(enriched_csv, index=False)
    #enrich with territory designations
    area_enriched = enrich_territory_designations(enriched_df, territory_designations)

    # Persist
    return area_enriched


def query_all_accounts_national() -> pd.DataFrame:
        """
        Query pull to get all the account info consolidated into one dataframe
        """
        query = """
            WITH state_accounts AS (
                SELECT
                    a.SALESFORCE_ACCOUNT_ID,
                    a.ACCOUNT_NAME              AS ACCOUNT_NAME,
                    a.ACCOUNT_OWNER,
                    a.ACCOUNT_OWNER_ID,
                    a.BOB_OWNER,
                    a.BILLING_CITY,
                    a.BILLING_STATE,
                    a.BILLING_POSTAL_CODE,
                    acct.BILLING_STREET         AS BILLING_STREET,
                    a.ACCOUNT_OWNER_IS_ACTIVE,
                    a.ACCOUNT_TYPE,
                    a.ACCOUNT_SUBTYPE,
                    a.AUTO_TIER_ACCOUNT,

                    a.REP_TIER_ACCOUNT,
                    a.ULTIMATE_PARENT_ACCOUNT,
                    a.ULTIMATE_PARENT_ACCOUNT_ID

                FROM PUBLISHED_DATA.GOLD__OUTREACH.GOLD_OUTREACH_CURRENT_STATE_REFERRAL_ACCOUNTS a
                LEFT JOIN LAKE_SALESFORCE.SALESFORCE.ACCOUNT acct
                    ON acct.ID = a.SALESFORCE_ACCOUNT_ID
                AND acct.IS_DELETED = FALSE
                AND acct.IS_PERSON_ACCOUNT = FALSE
            ),

            latest_owner_change AS (
                SELECT
                    ah.ACCOUNT_ID    AS SALESFORCE_ACCOUNT_ID,
                    ah.OLD_VALUE     AS PREVIOUS_OWNER,
                    ah.NEW_VALUE     AS NEW_OWNER_ID,
                    ah.CREATED_DATE  AS OWNER_CHANGED_AT
                FROM LAKE_SALESFORCE.SALESFORCE.ACCOUNT_HISTORY ah
                JOIN state_accounts sa
                ON sa.SALESFORCE_ACCOUNT_ID = ah.ACCOUNT_ID
                WHERE ah.FIELD = 'Owner'
                AND ah.IS_DELETED = FALSE
                AND ah.DATA_TYPE = 'Text'
                AND COALESCE(ah._FIVETRAN_DELETED, FALSE) = FALSE
                QUALIFY ROW_NUMBER() OVER (
                    PARTITION BY ah.ACCOUNT_ID
                    ORDER BY ah.CREATED_DATE DESC
                ) = 1
            ),

            active_direct_contacts_by_account AS (
                SELECT
                    acr.ACCOUNT_ID AS SALESFORCE_ACCOUNT_ID,
                    COUNT(DISTINCT acr.CONTACT_ID) AS NUM_ACTIVE_DIRECT_CONTACTS
                FROM LAKE_SALESFORCE.SALESFORCE.ACCOUNT_CONTACT_RELATION acr
                JOIN state_accounts sa
                ON sa.SALESFORCE_ACCOUNT_ID = acr.ACCOUNT_ID
                WHERE acr.IS_DIRECT = TRUE
                AND acr.IS_ACTIVE = TRUE
                AND acr.IS_DELETED = FALSE
                AND COALESCE(acr._FIVETRAN_DELETED, FALSE) = FALSE
                GROUP BY acr.ACCOUNT_ID
            ),

            opps_by_account AS (
                SELECT
                    o.SALESFORCE_ACCOUNT_ID,

                    -- all-time
                    COUNT(DISTINCT o.SALESFORCE_OPPORTUNITY_ID) AS ALL_TIME_OPPS,
                    COUNT(DISTINCT CASE WHEN o.DATE_BPS_COMPLETED IS NOT NULL THEN o.SALESFORCE_OPPORTUNITY_ID END) AS ALL_TIME_BPS,
                    COUNT(DISTINCT CASE WHEN o.DATE_IOP_COMPLETED IS NOT NULL THEN o.SALESFORCE_OPPORTUNITY_ID END) AS ALL_TIME_ADMITS,

                    -- last 3 months
                    COUNT(DISTINCT CASE WHEN o.OPPORTUNITY_CREATED_DATE >= DATEADD(month, -3, CURRENT_DATE) THEN o.SALESFORCE_OPPORTUNITY_ID END) AS L3M_OPPS,
                    COUNT(DISTINCT CASE WHEN o.OPPORTUNITY_CREATED_DATE >= DATEADD(month, -3, CURRENT_DATE) AND o.DATE_BPS_COMPLETED IS NOT NULL THEN o.SALESFORCE_OPPORTUNITY_ID END) AS L3M_BPS,
                    COUNT(DISTINCT CASE WHEN o.OPPORTUNITY_CREATED_DATE >= DATEADD(month, -3, CURRENT_DATE) AND o.DATE_IOP_COMPLETED IS NOT NULL THEN o.SALESFORCE_OPPORTUNITY_ID END) AS L3M_ADMITS,

                    -- last 6 months
                    COUNT(DISTINCT CASE WHEN o.OPPORTUNITY_CREATED_DATE >= DATEADD(month, -6, CURRENT_DATE) THEN o.SALESFORCE_OPPORTUNITY_ID END) AS L6M_OPPS,
                    COUNT(DISTINCT CASE WHEN o.OPPORTUNITY_CREATED_DATE >= DATEADD(month, -6, CURRENT_DATE) AND o.DATE_BPS_COMPLETED IS NOT NULL THEN o.SALESFORCE_OPPORTUNITY_ID END) AS L6M_BPS,
                    COUNT(DISTINCT CASE WHEN o.OPPORTUNITY_CREATED_DATE >= DATEADD(month, -6, CURRENT_DATE) AND o.DATE_IOP_COMPLETED IS NOT NULL THEN o.SALESFORCE_OPPORTUNITY_ID END) AS L6M_ADMITS,

                    -- last 12 months
                    COUNT(DISTINCT CASE WHEN o.OPPORTUNITY_CREATED_DATE >= DATEADD(month, -12, CURRENT_DATE) THEN o.SALESFORCE_OPPORTUNITY_ID END) AS L12M_OPPS,
                    COUNT(DISTINCT CASE WHEN o.OPPORTUNITY_CREATED_DATE >= DATEADD(month, -12, CURRENT_DATE) AND o.DATE_BPS_COMPLETED IS NOT NULL THEN o.SALESFORCE_OPPORTUNITY_ID END) AS L12M_BPS,
                    COUNT(DISTINCT CASE WHEN o.OPPORTUNITY_CREATED_DATE >= DATEADD(month, -12, CURRENT_DATE) AND o.DATE_IOP_COMPLETED IS NOT NULL THEN o.SALESFORCE_OPPORTUNITY_ID END) AS L12M_ADMITS

                FROM PUBLISHED_DATA.GOLD__OUTREACH.GOLD_OUTREACH_OPPORTUNITIES o
                JOIN state_accounts sa
                ON o.SALESFORCE_ACCOUNT_ID = sa.SALESFORCE_ACCOUNT_ID
                WHERE o.SALESFORCE_ACCOUNT_ID IS NOT NULL
                GROUP BY o.SALESFORCE_ACCOUNT_ID
            ),

            acts_by_account AS (
                SELECT
                    a_ct.SALESFORCE_ACCOUNT_ID,

                    -- all-time
                    COUNT(DISTINCT a_ct.SALESFORCE_ACTIVITY_ID) AS ALL_TIME_ACTIVITIES,

                    -- last 3 months
                    COUNT(DISTINCT CASE WHEN a_ct.ACTIVITY_CREATED_DATE >= DATEADD(month, -3, CURRENT_DATE) THEN a_ct.SALESFORCE_ACTIVITY_ID END) AS L3M_ACTIVITIES,

                    -- last 6 months
                    COUNT(DISTINCT CASE WHEN a_ct.ACTIVITY_CREATED_DATE >= DATEADD(month, -6, CURRENT_DATE) THEN a_ct.SALESFORCE_ACTIVITY_ID END) AS L6M_ACTIVITIES,

                    -- last 12 months
                    COUNT(DISTINCT CASE WHEN a_ct.ACTIVITY_CREATED_DATE >= DATEADD(month, -12, CURRENT_DATE) THEN a_ct.SALESFORCE_ACTIVITY_ID END) AS L12M_ACTIVITIES

                FROM PUBLISHED_DATA.GOLD__OUTREACH.GOLD_OUTREACH_ACTIVITIES a_ct
                JOIN state_accounts sa
                ON a_ct.SALESFORCE_ACCOUNT_ID = sa.SALESFORCE_ACCOUNT_ID
                WHERE a_ct.SALESFORCE_ACCOUNT_ID IS NOT NULL
                AND a_ct.ACTIVITY_TYPE_HISTORICAL_SUBJECT_BASED IN (
                    'Call',
                    'In Person Meeting',
                    'Materials Drop-Off',
                    'Visit',
                    'Virtual Meeting'
                )
                GROUP BY a_ct.SALESFORCE_ACCOUNT_ID
            )

            SELECT
                sa.ACCOUNT_OWNER_ID        AS ACCOUNT_OWNER_ID,
                sa.ACCOUNT_OWNER           AS ACCOUNT_OWNER,
                sa.BOB_OWNER               AS BOB_OWNER,
                sa.SALESFORCE_ACCOUNT_ID   AS SALESFORCE_ACCOUNT_ID,
                sa.ACCOUNT_NAME            AS ACCOUNT_NAME,
                sa.BILLING_STREET          AS BILLING_STREET,
                sa.BILLING_CITY            AS BILLING_CITY,
                sa.BILLING_STATE           AS STATE,
                sa.BILLING_POSTAL_CODE     AS ZIP,
                sa.ACCOUNT_OWNER_IS_ACTIVE,
                sa.ACCOUNT_TYPE,
                sa.ACCOUNT_SUBTYPE,
                sa.AUTO_TIER_ACCOUNT,

                sa.REP_TIER_ACCOUNT,
                sa.ULTIMATE_PARENT_ACCOUNT,
                sa.ULTIMATE_PARENT_ACCOUNT_ID,

                loc.PREVIOUS_OWNER AS PREVIOUS_OWNER,

                COALESCE(adc.NUM_ACTIVE_DIRECT_CONTACTS, 0) AS NUM_ACTIVE_DIRECT_CONTACTS,

                -- Opps windows (renamed)
                COALESCE(oba.ALL_TIME_OPPS,   0) AS ALL_TIME_OPPS,
                COALESCE(oba.ALL_TIME_BPS,    0) AS ALL_TIME_BPS,
                COALESCE(oba.ALL_TIME_ADMITS, 0) AS ALL_TIME_ADMITS,

                COALESCE(oba.L3M_OPPS,   0) AS L3M_OPPS,
                COALESCE(oba.L3M_BPS,    0) AS L3M_BPS,
                COALESCE(oba.L3M_ADMITS, 0) AS L3M_ADMITS,

                COALESCE(oba.L6M_OPPS,   0) AS L6M_OPPS,
                COALESCE(oba.L6M_BPS,    0) AS L6M_BPS,
                COALESCE(oba.L6M_ADMITS, 0) AS L6M_ADMITS,

                COALESCE(oba.L12M_OPPS,   0) AS L12M_OPPS,
                COALESCE(oba.L12M_BPS,    0) AS L12M_BPS,
                COALESCE(oba.L12M_ADMITS, 0) AS L12M_ADMITS,

                -- Activities windows (renamed)
                COALESCE(aba.ALL_TIME_ACTIVITIES, 0) AS ALL_TIME_ACTIVITIES,
                COALESCE(aba.L3M_ACTIVITIES,      0) AS L3M_ACTIVITIES,
                COALESCE(aba.L6M_ACTIVITIES,      0) AS L6M_ACTIVITIES,
                COALESCE(aba.L12M_ACTIVITIES,     0) AS L12M_ACTIVITIES

            FROM state_accounts sa
            LEFT JOIN latest_owner_change loc
            ON sa.SALESFORCE_ACCOUNT_ID = loc.SALESFORCE_ACCOUNT_ID
            LEFT JOIN active_direct_contacts_by_account adc
            ON sa.SALESFORCE_ACCOUNT_ID = adc.SALESFORCE_ACCOUNT_ID
            LEFT JOIN opps_by_account oba
            ON sa.SALESFORCE_ACCOUNT_ID = oba.SALESFORCE_ACCOUNT_ID
            LEFT JOIN acts_by_account aba
            ON sa.SALESFORCE_ACCOUNT_ID = aba.SALESFORCE_ACCOUNT_ID;
        """

        return query_to_df(query)


