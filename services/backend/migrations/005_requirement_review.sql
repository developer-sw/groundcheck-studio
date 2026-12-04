CREATE TABLE extraction_runs (
    project_id text, id text, request jsonb NOT NULL, inputs jsonb NOT NULL,
    fingerprint jsonb NOT NULL, actor text NOT NULL, result jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (project_id,id), FOREIGN KEY (project_id,id) REFERENCES jobs
);
CREATE TABLE requirement_candidates (
    project_id text, id text, run_id text NOT NULL, document jsonb NOT NULL,
    PRIMARY KEY (project_id,id), FOREIGN KEY (project_id,run_id) REFERENCES extraction_runs
);
CREATE INDEX requirement_candidates_run ON requirement_candidates(project_id,run_id);
CREATE TABLE requirement_decisions (
    project_id text, id text, candidate_id text NOT NULL, document jsonb NOT NULL,
    sequence bigint GENERATED ALWAYS AS IDENTITY,
    PRIMARY KEY(project_id,id), FOREIGN KEY(project_id,candidate_id) REFERENCES requirement_candidates
);
CREATE INDEX latest_requirement_decision ON requirement_decisions(project_id,candidate_id,sequence DESC);
