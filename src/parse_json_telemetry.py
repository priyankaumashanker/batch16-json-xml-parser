# --------------------------------------------------------------
# Script       : parse_json_telemetry.py
# Objective    : Load cold-chain temperature readings (JSON) into the
#                database and flag unsafe temperatures
# Created By   : Priyanka U
# Created Date : 18-12-2026
# Modified By  :
# Modified Date:
# --------------------------------------------------------------
 
# PSEUDOCODE
# 1. Read settings and start logging
# 2. Connect to the database and create the tables
# 3. Read the JSON file
# 4. Make one row for each temperature reading
# 5. Mark each row SAFE or EXCURSION_BREACH
# 6. Empty the table and insert the rows
# 7. Check the row count in the database and log the summary


# Standard library imports
import configparser               # reads the .ini settings file
import logging                    # records progress, warnings and errors
import sys                        # used to exit with an error code
from datetime import datetime     # timestamps for logs and file names
from pathlib import Path          # OS-independent file paths
import json                       # parses the telemetry input file

# Third-party imports (SQLAlchemy)
from sqlalchemy import create_engine, text   # DB connection and raw SQL
from sqlalchemy.engine import URL            # builds a safe connection URL

# Project root: two levels above this file (script folder -> project folder),
ROOT = Path(__file__).resolve().parent.parent

# Logger for this module; it is configured later in setup_logging()
logger = logging.getLogger(__name__)
TIME_FORMAT = "%d/%m/%Y %H:%M:%S"


# Read the settings file
def load_config():
    config = configparser.ConfigParser(interpolation=None)
    if not config.read(ROOT / "config" / "settings.ini"):
        raise FileNotFoundError("config/settings.ini not found")
    return config


# Set up logging to the screen and log files
def setup_logging(config):
    shared_log = ROOT / config["paths"]["log_file"]
    shared_log.parent.mkdir(parents=True, exist_ok=True)
    run_log = shared_log.parent / f"{Path(__file__).stem}_{datetime.now():%Y%m%d_%H%M%S}.log"
    logging.basicConfig(
        level=logging.INFO,   # show INFO, WARNING and ERROR messages
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt=TIME_FORMAT,  # date and time style of each log line
        handlers=[
            logging.StreamHandler(),                            # console
            logging.FileHandler(shared_log, encoding="utf-8"),  # shared log
            logging.FileHandler(run_log, encoding="utf-8"),     # this run only
        ],
    )


# Connect to PostgreSQL (or SQLite)
def get_engine(config):
    db = config["database"]   # the [database] section of settings.ini
    # SQLite option: used only when a non-empty 'url' value is present
    if db.get("url"):
        (ROOT / "data").mkdir(exist_ok=True)
        return create_engine(db["url"].replace("sqlite:///", f"sqlite:///{ROOT.as_posix()}/"))
    # Otherwise connect to PostgreSQL; 
    return create_engine(URL.create(
        "postgresql+psycopg2",   # database type + Python driver
        username=db["user"], password=db["password"],
        host=db["host"], port=db.getint("port"), database=db["dbname"],
    ))


# Create the tables if they do not exist
def init_schema(engine, config):
    sql = (ROOT / config["paths"]["sql_init_file"]).read_text(encoding="utf-8")
    if engine.dialect.name == "sqlite":
        sql = sql.replace("SERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
    with engine.begin() as conn:
        for statement in sql.split(";"):
            if statement.strip():   # skip empty pieces
                conn.execute(text(statement))


# Empty and reload the table, so re-runs create no duplicates
def replace_table(engine, table, records):
    columns = list(records[0])
    insert = text(f"INSERT INTO {table} ({', '.join(columns)}) "
                  f"VALUES ({', '.join(':' + c for c in columns)})")
    with engine.begin() as conn:
        if engine.dialect.name == "sqlite":
            conn.execute(text(f"DELETE FROM {table}"))
        else:
            conn.execute(text(f"TRUNCATE TABLE {table} RESTART IDENTITY"))
        conn.execute(insert, records)


# Check that the rows really reached the database
def validate_table(engine, table, expected_rows):
    with engine.connect() as conn:
        count = conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
    if count != expected_rows:
        raise ValueError(f"{table} has {count} rows, expected {expected_rows}")


# Turn nested readings into flat rows
def flatten(shipments, min_temp, max_temp):
    records = []
    for item in shipments:
        carrier = item.get("carrier") or {}
        route = item.get("route") or {}
        for reading in item.get("readings") or []:
            temp = reading.get("temp_celsius")
            timestamp = reading.get("timestamp")
            if temp is None or not timestamp or not item.get("shipment_id"):
                logger.warning("Skipped incomplete reading: %s", reading)
                continue   # move on to the next reading
            breach = temp < min_temp or temp > max_temp
            records.append({
                "shipment_id": item["shipment_id"],
                # Missing text fields are stored as 'UNKNOWN'
                "carrier_name": carrier.get("name") or "UNKNOWN",
                "origin_hub": route.get("origin_hub") or "UNKNOWN",
                "destination_site": route.get("destination_site") or "UNKNOWN",
                "sensor_timestamp": timestamp,
                "temp_celsius": temp,
                "compliance_status": "EXCURSION_BREACH" if breach else "SAFE",
            })
    return records


# Run all the steps in order
def main():
    script = Path(__file__).name
    config = load_config()
    setup_logging(config)
    logger.info("%s started at %s", script, datetime.now().strftime(TIME_FORMAT))
    try:
        # Step 1: read the temperature limits from the settings file
        logger.info("step_1: Reading configuration file started")
        limits = config["compliance"]   # the [compliance] section
        min_temp = limits.getfloat("min_safe_temp_c")
        max_temp = limits.getfloat("max_safe_temp_c")
        logger.info("step_1 completed successfully.")

        # Step 2: connect to the database and create the tables
        logger.info("step_2: Connecting to the database and creating tables started")
        engine = get_engine(config)
        init_schema(engine, config)
        logger.info("step_2 database connection and table creation successful")

        # Step 3: read the JSON input file
        logger.info("step_3: Reading the JSON file started")
        path = ROOT / config["paths"]["json_input_file"]
        with path.open(encoding="utf-8") as file:   # file closes automatically
            shipments = json.load(file)             # expects a list of shipments
        logger.info("step_3 successfully completed.")

        # Step 4: flatten the readings and mark each one SAFE or BREACH
        logger.info("step_4: Flattening readings and checking temperatures started")
        records = flatten(shipments, min_temp, max_temp)
        if not records:
            raise ValueError("No records found; table left unchanged")
        excursions = sum(r["compliance_status"] == "EXCURSION_BREACH" for r in records)
        logger.info("step_4 successfully completed.")

        # Step 5: replace the table contents with the new rows
        logger.info("step_5: Loading rows into stg_json_cold_chain started")
        replace_table(engine, "stg_json_cold_chain", records)
        logger.info("step_5 successfully completed.")

        # Step 6: confirm the database holds the rows we loaded
        logger.info("step_6: Validating stg_json_cold_chain table started")
        validate_table(engine, "stg_json_cold_chain", len(records))
        logger.info("step_6 validation successfully completed. "
                    "Total rows persisted: %d | Excursions detected: %d", len(records), excursions)
    # Invalid JSON gets a short, clear message
    except json.JSONDecodeError as err:
        logger.error("Malformed input file: %s", err)
        logger.info("%s failed at %s", script, datetime.now().strftime(TIME_FORMAT))
        sys.exit(1)   # non-zero exit code signals failure
    # Any other error is logged with its full traceback
    except Exception:
        logger.exception("Script failed")
        logger.info("%s failed at %s", script, datetime.now().strftime(TIME_FORMAT))
        sys.exit(1)
    # Reached only when every step succeeded
    logger.info("%s completed at %s", script, datetime.now().strftime(TIME_FORMAT))


# Run main() only when the file is executed directly, not when imported
if __name__ == "__main__":
    main()