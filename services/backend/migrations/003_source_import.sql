-- Upload records retain the declared file metadata and project policy for each submission.
CREATE TABLE uploads (
    project_id text REFERENCES projects, id text, actor text NOT NULL,
    request jsonb NOT NULL, session jsonb NOT NULL, data_policy text NOT NULL,
    expires_at timestamptz NOT NULL, received boolean NOT NULL DEFAULT false,
    source_id text, PRIMARY KEY(project_id,id),
    FOREIGN KEY(project_id,source_id) REFERENCES source_versions
);
CREATE INDEX sources_content_hash ON source_versions(project_id,(document->>'sha256'));
CREATE TABLE source_downloads (
    project_id text, ticket uuid NOT NULL, actor text NOT NULL, source_id text NOT NULL,
    expires_at timestamptz NOT NULL, PRIMARY KEY(project_id,ticket),
    FOREIGN KEY(project_id,source_id) REFERENCES source_versions
);
CREATE TABLE calibrations (project_id text REFERENCES projects, id text, document jsonb NOT NULL,
    PRIMARY KEY(project_id,id));
CREATE TABLE mapping_profiles (project_id text REFERENCES projects, id text, document jsonb NOT NULL,
    PRIMARY KEY(project_id,id));
CREATE TABLE import_inputs (
    project_id text, job_id text, source_id text NOT NULL, request jsonb NOT NULL,
    fingerprint char(64) NOT NULL, stage text NOT NULL DEFAULT 'queued',
    PRIMARY KEY(project_id,job_id), UNIQUE(project_id,fingerprint),
    FOREIGN KEY(project_id,job_id) REFERENCES jobs, FOREIGN KEY(project_id,source_id) REFERENCES source_versions
);
CREATE TABLE import_attempts (
    project_id text, job_id text, attempt integer, state text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(), finished_at timestamptz, reason text,
    PRIMARY KEY(project_id,job_id,attempt), FOREIGN KEY(project_id,job_id) REFERENCES import_inputs
);
CREATE TABLE import_results (
    project_id text, id text, document jsonb NOT NULL, PRIMARY KEY(project_id,id),
    FOREIGN KEY(project_id,id) REFERENCES import_inputs
);
CREATE TABLE import_candidates (
    project_id text, id text, result_id text NOT NULL, document jsonb NOT NULL,
    PRIMARY KEY(project_id,id), FOREIGN KEY(project_id,result_id) REFERENCES import_results
);
CREATE INDEX import_candidate_page ON import_candidates(project_id,result_id,id);
CREATE TABLE geometry_assets (
    project_id text, id text, source_id text NOT NULL, evidence_id text NOT NULL,
    frame_id text NOT NULL, asset_type text NOT NULL, sha256 char(64) NOT NULL, storage_key text NOT NULL,
    PRIMARY KEY(project_id,id), FOREIGN KEY(project_id,source_id) REFERENCES source_versions,
    FOREIGN KEY(project_id,evidence_id) REFERENCES evidence, FOREIGN KEY(project_id,frame_id) REFERENCES frames
);
