-- Solver inputs, evaluated alternatives and changes of comparison weights retain their own identities.
CREATE TABLE generation_runs (
    project_id text NOT NULL, id text NOT NULL, branch_id text NOT NULL, context_id text NOT NULL,
    basis_id text, actor text NOT NULL, request jsonb NOT NULL, pins jsonb NOT NULL, fingerprint jsonb NOT NULL,
    sequence bigint GENERATED ALWAYS AS IDENTITY,
    PRIMARY KEY(project_id,id),
    FOREIGN KEY(project_id,id) REFERENCES jobs,
    FOREIGN KEY(project_id,branch_id) REFERENCES branches,
    FOREIGN KEY(project_id,context_id) REFERENCES contexts,
    FOREIGN KEY(project_id,basis_id) REFERENCES impact_basis_versions
);
CREATE INDEX generation_history ON generation_runs(project_id,branch_id,sequence DESC);
CREATE TABLE generation_alternatives (
    project_id text NOT NULL, run_id text NOT NULL, id text NOT NULL, parent_id text,
    change_set_id text NOT NULL, preview_id text NOT NULL, document jsonb NOT NULL,
    sequence bigint GENERATED ALWAYS AS IDENTITY,
    PRIMARY KEY(project_id,run_id,id),
    UNIQUE(project_id,change_set_id), UNIQUE(project_id,run_id,parent_id),
    FOREIGN KEY(project_id,run_id) REFERENCES generation_runs,
    FOREIGN KEY(project_id,id) REFERENCES branches,
    FOREIGN KEY(project_id,run_id,parent_id) REFERENCES generation_alternatives,
    FOREIGN KEY(project_id,change_set_id) REFERENCES change_sets,
    FOREIGN KEY(project_id,preview_id) REFERENCES previews
);
CREATE TABLE generation_outcomes (
    project_id text NOT NULL, run_id text NOT NULL, warnings jsonb NOT NULL,
    fixed_scope boolean NOT NULL, unmet_requirement_ids jsonb NOT NULL,
    PRIMARY KEY(project_id,run_id),
    FOREIGN KEY(project_id,run_id) REFERENCES generation_runs
);
CREATE TABLE generation_comparisons (
    project_id text NOT NULL, run_id text NOT NULL, id text NOT NULL, document jsonb NOT NULL,
    sequence bigint GENERATED ALWAYS AS IDENTITY,
    PRIMARY KEY(project_id,run_id,id), FOREIGN KEY(project_id,run_id) REFERENCES generation_runs
);
CREATE INDEX generation_comparison_history ON generation_comparisons(project_id,run_id,sequence DESC);
CREATE TRIGGER immutable_generation BEFORE UPDATE OR DELETE ON generation_runs
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_alternative BEFORE UPDATE OR DELETE ON generation_alternatives
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_generation_outcome BEFORE UPDATE OR DELETE ON generation_outcomes
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_generation_comparison BEFORE UPDATE OR DELETE ON generation_comparisons
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
