"""
Snowflake connection credentials.

This module contains the Snowflake connection parameters.
Keep this file secure and do not commit sensitive credentials to version control.

**Rename to snowflake_config.py and fill in the credentials**
"""

# Snowflake connection parameters
SNOWFLAKE_USER = "@CHARLIEHEALTH.COM" #your CH email here
SNOWFLAKE_AUTHENTICATOR = "externalbrowser"
SNOWFLAKE_ACCOUNT = "CHARLIEHEALTH-EDP_PROD"
SNOWFLAKE_WAREHOUSE = "ANALYSIS"
SNOWFLAKE_DATABASE = "PUBLISHED_DATA"
SNOWFLAKE_SCHEMA = "GOLD__OUTREACH"
SNOWFLAKE_ROLE = "TEAM_GROWTH_STRATEGY"


def get_snowflake_connection_params():
    """
    Returns a dictionary of Snowflake connection parameters.
    
    Returns:
        dict: Connection parameters for snowflake.connector.connect()
    """
    return {
        "user": SNOWFLAKE_USER,
        "authenticator": SNOWFLAKE_AUTHENTICATOR,
        "account": SNOWFLAKE_ACCOUNT,
        "warehouse": SNOWFLAKE_WAREHOUSE,
        "database": SNOWFLAKE_DATABASE,
        "schema": SNOWFLAKE_SCHEMA,
        "role": SNOWFLAKE_ROLE,
    }

