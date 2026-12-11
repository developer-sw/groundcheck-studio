-- All trial facts are append-only. The sealed source and scoring versions survive upgrades.
CREATE TABLE benchmark_files (
    sha256 text PRIMARY KEY, content bytea NOT NULL
);
CREATE TABLE benchmark_trials (
    project_id text NOT NULL REFERENCES projects(project_id), id text NOT NULL,
    actor text NOT NULL, pair_id text NOT NULL, period integer NOT NULL CHECK (period IN (1, 2)),
    plan jsonb NOT NULL, protocol jsonb NOT NULL, answer_key jsonb NOT NULL,
    started_at timestamptz NOT NULL, sequence bigint GENERATED ALWAYS AS IDENTITY,
    PRIMARY KEY(project_id,id), UNIQUE(project_id,pair_id,period)
);
CREATE INDEX benchmark_trial_history ON benchmark_trials(project_id,sequence DESC);
CREATE TABLE benchmark_observations (
    project_id text NOT NULL, run_id text NOT NULL, id text NOT NULL,
    document jsonb NOT NULL, sequence bigint GENERATED ALWAYS AS IDENTITY,
    PRIMARY KEY(project_id,id), FOREIGN KEY(project_id,run_id) REFERENCES benchmark_trials
);
CREATE INDEX benchmark_observation_order ON benchmark_observations(project_id,run_id,sequence);
CREATE TABLE benchmark_results (
    project_id text NOT NULL, run_id text NOT NULL, document jsonb NOT NULL,
    PRIMARY KEY(project_id,run_id), FOREIGN KEY(project_id,run_id) REFERENCES benchmark_trials
);
DO $$
DECLARE item text;
BEGIN
    FOREACH item IN ARRAY ARRAY['benchmark_files','benchmark_trials','benchmark_observations','benchmark_results'] LOOP
        EXECUTE format('CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit()',item);
    END LOOP;
END $$;
