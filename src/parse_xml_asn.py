# --------------------------------------------------------------
# Script       : parse_xml_asn.py
# Objective    : Load a supplier's Advance Shipping Notice (XML)
#                into the database
# Created By   : Priyanka U
# Created Date : 18-12-2026
# Modified By  :
# Modified Date:
# --------------------------------------------------------------

# PSEUDOCODE
# 1. Read settings and start logging
# 2. Connect to the database and create the tables
# 3. Read the XML file
# 4. Get the header details (ASN id, supplier, date)
# 5. Make one row for each item and calculate its total
# 6. Empty the table and insert the rows
# 7. Check the row count in the database and log the summary


# Standard library imports
import configparser               # reads the .ini settings file
import logging                    # records progress, warnings and errors
import sys                        # used to exit with an error code
from datetime import datetime     # timestamps for logs and file names
from pathlib import Path          # OS-independent file paths
import xml.etree.ElementTree as ET   # parses the XML input file

# Third-party imports (SQLAlchemy)
from sqlalchemy import create_engine, text   # DB connection and raw SQL
from sqlalchemy.engine import URL            # builds a safe connection URL

# Project root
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
    db = config["database"]  
    # SQLite option: used only when a non-empty 'url' value is present
    if db.get("url"):
        (ROOT / "data").mkdir(exist_ok=True)
        return create_engine(db["url"].replace("sqlite:///", f"sqlite:///{ROOT.as_posix()}/"))
    # Otherwise connect to PostgreSQL; URL.create handles special characters
    return create_engine(URL.create(
        "postgresql+psycopg2",   # database type + Python driver
        username=db["user"], password=db["password"],
        host=db["host"], port=db.getint("port"), database=db["dbname"],
    ))


# Create the tables if they do not exist
def init_schema(engine, config):
    sql = (ROOT / config["paths"]["sql_init_file"]).read_text(encoding="utf-8")
    # SQLite has no SERIAL type, so swap in its auto-increment syntax
    if engine.dialect.name == "sqlite":
        sql = sql.replace("SERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
    # begin() opens a transaction: commits on success, rolls back on error
    with engine.begin() as conn:
        for statement in sql.split(";"):
            if statement.strip():   # skip empty pieces
                conn.execute(text(statement))


# Empty and reload the table, so re-runs create no duplicates
def replace_table(engine, table, records):
    # Column names are taken from the keys of the first record
    columns = list(records[0])
    insert = text(f"INSERT INTO {table} ({', '.join(columns)}) "
                  f"VALUES ({', '.join(':' + c for c in columns)})")
    # Delete and insert share a transaction, so a failed load keeps the old data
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


# Turn XML items into flat rows
def flatten(root):
    header = root.find("ShipmentHeader")
    asn_id = root.get("asn_id")
    supplier = root.get("supplier")
    dispatch_date = header.get("dispatch_date") if header is not None else None
    if not (asn_id and supplier and dispatch_date):
        raise ValueError("asn_id, supplier or dispatch_date is missing")

    records = []
    # Loop over each <Item> inside <Items>
    for item in root.findall("./Items/Item"):
        drug_code = item.findtext("drug_code", default="").strip()
        batch_no = item.findtext("batch_no", default="").strip()
        try:
            vials = int(item.findtext("shipped_vials", default=""))
            cost = float(item.findtext("unit_cost_usd", default=""))
        except ValueError:
            logger.warning("Skipped item with bad number: %s %s", drug_code, batch_no)
            continue   # move on to the next item
        if not (drug_code and batch_no):
            logger.warning("Skipped item with missing drug_code or batch_no")
            continue
        records.append({
            "asn_id": asn_id,
            "supplier_name": supplier,
            "dispatch_date": dispatch_date,
            "drug_code": drug_code,
            "batch_no": batch_no,
            "shipped_vials": vials,
            "unit_cost_usd": cost,
            # Line value = vials x cost per vial
            "line_total_usd": round(vials * cost, 2),
        })
    return records


# Run all the steps in order
def main():
    script = Path(__file__).name
    config = load_config()
    setup_logging(config)
    logger.info("%s started at %s", script, datetime.now().strftime(TIME_FORMAT))
    try:
        # Step 1: read the input file location from the settings file
        logger.info("step_1: Reading configuration file started")
        path = ROOT / config["paths"]["xml_input_file"]
        logger.info("step_1 completed successfully.")

        # Step 2: connect to the database and create the tables
        logger.info("step_2: Connecting to the database and creating tables started")
        engine = get_engine(config)
        init_schema(engine, config)
        logger.info("step_2 database connection and table creation successful")

        # Step 3: read and parse the XML input file
        logger.info("step_3: Reading the XML file started")
        root = ET.parse(path).getroot()   # top-level XML element
        logger.info("step_3 successfully completed.")

        # Step 4: read the header, build one row per item, calculate line totals
        logger.info("step_4: Extracting header and items, calculating line totals started")
        records = flatten(root)
        if not records:
            raise ValueError("No records found; table left unchanged")
        # Total shipment value = sum of all line totals
        total = sum(r["line_total_usd"] for r in records)
        logger.info("step_4 successfully completed.")

        # Step 5: replace the table contents with the new rows
        logger.info("step_5: Loading rows into stg_xml_supplier_asn started")
        replace_table(engine, "stg_xml_supplier_asn", records)
        logger.info("step_5 successfully completed.")

        # Step 6: confirm the database holds the rows we loaded
        logger.info("step_6: Validating stg_xml_supplier_asn table started")
        validate_table(engine, "stg_xml_supplier_asn", len(records))
        logger.info("step_6 validation successfully completed. "
                    "Total rows loaded: %d | Shipment valuation: $%s", len(records), f"{total:,.2f}")
    # Badly formed XML gets a short, clear message
    except ET.ParseError as err:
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