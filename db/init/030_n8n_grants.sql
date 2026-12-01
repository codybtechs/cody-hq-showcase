-- n8n database: n8n_app owns the database and may manage its own schema there.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO n8n_app;
