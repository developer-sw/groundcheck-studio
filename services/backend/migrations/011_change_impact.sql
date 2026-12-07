-- Extend the existing job queue; spatial scenes and quantity results retain their original owners.
CREATE TABLE change_impact_runs (
    project_id text NOT NULL,
    id text NOT NULL,
    branch_id text NOT NULL,
    base_context_id text NOT NULL,
    candidate_context_id text NOT NULL,
    preview_id text NOT NULL,
    basis_id text NOT NULL,
    actor text NOT NULL,
    pins jsonb NOT NULL,
    scenario jsonb,
    fingerprint jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    sequence bigint GENERATED ALWAYS AS IDENTITY,
    PRIMARY KEY (project_id, id),
    FOREIGN KEY (project_id, id) REFERENCES jobs,
    FOREIGN KEY (project_id, branch_id) REFERENCES branches,
    FOREIGN KEY (project_id, base_context_id) REFERENCES contexts,
    FOREIGN KEY (project_id, candidate_context_id) REFERENCES contexts,
    FOREIGN KEY (project_id, preview_id) REFERENCES previews,
    FOREIGN KEY (project_id, basis_id) REFERENCES impact_basis_versions,
    CHECK (base_context_id <> candidate_context_id)
);
CREATE INDEX change_impact_history ON change_impact_runs(project_id, branch_id, sequence DESC);
CREATE TABLE change_impact_spatial_refs (
    project_id text NOT NULL, run_id text NOT NULL, spatial_id text NOT NULL,
    role text NOT NULL CHECK (role IN ('base_quantity','candidate_quantity','spatial_check','physical_analysis')),
    PRIMARY KEY (project_id, run_id, spatial_id),
    FOREIGN KEY (project_id, run_id) REFERENCES change_impact_runs,
    FOREIGN KEY (project_id, spatial_id) REFERENCES spatial_results
);
CREATE TABLE change_impact_results (
    project_id text NOT NULL, run_id text NOT NULL, document jsonb NOT NULL,
    PRIMARY KEY (project_id, run_id),
    FOREIGN KEY (project_id, run_id) REFERENCES change_impact_runs
);
CREATE TRIGGER immutable_impact_run BEFORE UPDATE OR DELETE ON change_impact_runs
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_impact_run_ref BEFORE UPDATE OR DELETE ON change_impact_spatial_refs
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_impact_result BEFORE UPDATE OR DELETE ON change_impact_results
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
