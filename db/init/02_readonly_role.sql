-- The role AskDB queries with: SELECT only, and no access to personal columns.
\connect chinook
\getenv readonly_password READONLY_DB_PASSWORD

CREATE ROLE askdb_readonly LOGIN PASSWORD :'readonly_password';
ALTER ROLE askdb_readonly SET default_transaction_read_only = on;

-- Every role gets CONNECT and TEMP by default; TEMP would allow creating tables.
REVOKE ALL ON DATABASE chinook FROM PUBLIC;
GRANT CONNECT ON DATABASE chinook TO askdb_readonly;

GRANT SELECT ON album, artist, genre, invoice_line, media_type, playlist, playlist_track, track
    TO askdb_readonly;

-- Columns are listed one by one so that a new column stays hidden until it is added here.
GRANT SELECT (customer_id, first_name, last_name, company, city, state, country, support_rep_id)
    ON customer TO askdb_readonly;
GRANT SELECT (employee_id, last_name, first_name, title, reports_to, hire_date, city, state, country)
    ON employee TO askdb_readonly;
GRANT SELECT (invoice_id, customer_id, invoice_date, billing_city, billing_state, billing_country, total)
    ON invoice TO askdb_readonly;

-- Without statistics the scan limit guesses too low, until PostgreSQL gathers them itself about a minute later.
ANALYZE;
