-- Safe to run many times. Loaded by `layover.storage.db.init_schema`, which runs it one
-- statement at a time: keep every semicolon at the end of a statement, none in a comment.
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

-- One row per passage of the rules. `article` is null for passages that are not an article.
-- `embedding` always has 1536 numbers. `embedder_name` says which embedder made it, because
-- vectors from different embedders cannot be compared.
CREATE TABLE IF NOT EXISTS rule_chunks (
    id            integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source        text NOT NULL,
    article       text,
    heading       text NOT NULL,
    content       text NOT NULL,
    embedding     public.vector(1536) NOT NULL,
    embedder_name text NOT NULL
);
