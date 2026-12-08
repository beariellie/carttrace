-- Curated knowledge base for methodology retrieval (spec §6).
-- Applied by the migration identity, never by the runtime role.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS kb_chunks (
  chunk_id        text PRIMARY KEY,
  title           text NOT NULL,
  body            text NOT NULL,
  url             text NOT NULL,
  tags            text[] NOT NULL,
  kind            text NOT NULL CHECK (kind IN ('google_reference', 'project_definition')),
  topic           text,
  reviewed        date NOT NULL,
  content_sha256  text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
  corpus_version  text NOT NULL,
  embedding_model text NOT NULL,
  embedding       vector(768) NOT NULL
);

-- The runtime reads the active corpus and nothing else.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'kb_reader') THEN
    CREATE ROLE kb_reader NOLOGIN;
  END IF;
END
$$;
GRANT SELECT ON kb_chunks TO kb_reader;
