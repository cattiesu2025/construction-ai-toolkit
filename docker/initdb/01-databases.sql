-- The image creates construction_app (POSTGRES_DB). The AI service gets its own
-- database; its Alembic migrations create the pgvector extension there.
CREATE DATABASE construction_ai OWNER construction;
