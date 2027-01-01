-- A recheck changes the evidence context, never the approved spatial revision.
CREATE TABLE inspection_runs (
    project_id text, id text, branch_id text NOT NULL, context_id text NOT NULL,
    prior_id text, sequence bigint GENERATED ALWAYS AS IDENTITY, document jsonb NOT NULL,
    PRIMARY KEY (project_id,id),
    UNIQUE (project_id,branch_id,context_id),
    FOREIGN KEY (project_id,branch_id,context_id) REFERENCES branch_review_contexts,
    FOREIGN KEY (project_id,prior_id) REFERENCES inspection_runs
);

CREATE TABLE inspection_bindings (
    project_id text, branch_id text, context_id text, prior_id text NOT NULL,
    role text NOT NULL CHECK (role IN ('order','quantity','drawing')),
    import_id text NOT NULL, actor text NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (project_id,branch_id,context_id),
    FOREIGN KEY (project_id,branch_id,context_id) REFERENCES branch_review_contexts,
    FOREIGN KEY (project_id,prior_id) REFERENCES inspection_runs,
    FOREIGN KEY (project_id,import_id) REFERENCES import_results
);

CREATE TABLE inspection_decisions (
    project_id text, id text, run_id text NOT NULL, entity_id text NOT NULL,
    scope text NOT NULL CHECK (scope IN ('order','completion')), document jsonb NOT NULL,
    PRIMARY KEY (project_id,id), UNIQUE(project_id,run_id,entity_id,scope),
    FOREIGN KEY (project_id,run_id) REFERENCES inspection_runs
);

CREATE TRIGGER immutable_inspection BEFORE UPDATE OR DELETE ON inspection_runs
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_binding BEFORE UPDATE OR DELETE ON inspection_bindings
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_inspection_decision BEFORE UPDATE OR DELETE ON inspection_decisions
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
