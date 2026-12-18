# Batch 16 Task 4: JSON and XML feed parser

## Setup
1. `pip install -r requirements.txt`
2. Copy `config/settings.example.ini` to `config/settings.ini` and set your password.
3. In PostgreSQL (as the postgres user):
   `CREATE USER pharma_admin WITH PASSWORD 'pharma_secret_pass';`
   `CREATE DATABASE pharma_ops_db OWNER pharma_admin;`

## Run
    python src/parse_json_telemetry.py
    python src/parse_xml_asn.py

## Verify
    SELECT * FROM stg_json_cold_chain ORDER BY record_id;
    SELECT * FROM stg_xml_supplier_asn ORDER BY asn_line_id;

Expected: 4 telemetry rows (2 breaches) and 3 ASN rows totalling $162,600.00.
