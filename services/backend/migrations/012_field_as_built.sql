-- A field report, a review decision, and the scene Apply receipt have separate lifecycles.
CREATE TABLE field_change_records (
    project_id text NOT NULL, id text NOT NULL, branch_id text NOT NULL,
    revision_id text NOT NULL, version bigint NOT NULL CHECK (version > 0),
    review_status text NOT NULL CHECK (review_status IN ('draft','submitted','in_review','approved','rejected','withdrawn')),
    action_status text NOT NULL CHECK (action_status IN ('not_reported','not_started','reported_in_progress','reported_done','verified')),
    PRIMARY KEY (project_id,id),
    FOREIGN KEY (project_id,branch_id) REFERENCES branches
);
CREATE INDEX field_change_list ON field_change_records (project_id,branch_id,id);
CREATE TABLE field_change_revisions (
    project_id text NOT NULL, field_id text NOT NULL, id text NOT NULL, version bigint NOT NULL,
    parent_id text, context_id text NOT NULL, basis_id text, impact_run_id text, document jsonb NOT NULL,
    PRIMARY KEY (project_id,field_id,id), UNIQUE(project_id,field_id,version),
    FOREIGN KEY (project_id,field_id) REFERENCES field_change_records,
    FOREIGN KEY (project_id,field_id,parent_id) REFERENCES field_change_revisions,
    FOREIGN KEY (project_id,context_id) REFERENCES contexts,
    FOREIGN KEY (project_id,basis_id) REFERENCES impact_basis_versions,
    FOREIGN KEY (project_id,impact_run_id) REFERENCES change_impact_results
);
ALTER TABLE field_change_records ADD FOREIGN KEY (project_id,id,revision_id)
    REFERENCES field_change_revisions(project_id,field_id,id) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE field_change_links (
    project_id text NOT NULL, change_set_id text NOT NULL, field_id text NOT NULL,
    PRIMARY KEY (project_id,change_set_id),
    FOREIGN KEY (project_id,change_set_id) REFERENCES change_sets,
    FOREIGN KEY (project_id,field_id) REFERENCES field_change_records
);
CREATE TABLE field_change_decisions (
    project_id text NOT NULL, field_id text NOT NULL, revision_id text NOT NULL,
    id text NOT NULL, version bigint NOT NULL, impact_run_id text, preview_id text, document jsonb NOT NULL,
    PRIMARY KEY (project_id,field_id,revision_id,id), UNIQUE (project_id,field_id,version),
    FOREIGN KEY (project_id,field_id,revision_id) REFERENCES field_change_revisions,
    FOREIGN KEY (project_id,impact_run_id) REFERENCES change_impact_results,
    FOREIGN KEY (project_id,preview_id) REFERENCES previews
);
CREATE TABLE field_change_actions (
    project_id text NOT NULL, field_id text NOT NULL, revision_id text NOT NULL,
    id text NOT NULL, version bigint NOT NULL, document jsonb NOT NULL,
    PRIMARY KEY (project_id,field_id,id), UNIQUE (project_id,field_id,version),
    FOREIGN KEY (project_id,field_id,revision_id) REFERENCES field_change_revisions
);
CREATE TABLE field_change_applications (
    project_id text NOT NULL, field_id text NOT NULL, revision_id text NOT NULL,
    decision_id text NOT NULL, event_sequence bigint NOT NULL, receipt_id text NOT NULL,
    actor text NOT NULL, operation text NOT NULL CHECK(operation='apply_change_set'), key text NOT NULL,
    document jsonb NOT NULL, PRIMARY KEY (project_id,field_id), UNIQUE(project_id,receipt_id),
    FOREIGN KEY (project_id,field_id,revision_id,decision_id) REFERENCES field_change_decisions,
    FOREIGN KEY (project_id,actor,operation,key) REFERENCES command_receipts,
    FOREIGN KEY (project_id,event_sequence) REFERENCES events
);
CREATE TRIGGER immutable_field_revision BEFORE UPDATE OR DELETE ON field_change_revisions
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_field_link BEFORE UPDATE OR DELETE ON field_change_links
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_field_decision BEFORE UPDATE OR DELETE ON field_change_decisions
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_field_action BEFORE UPDATE OR DELETE ON field_change_actions
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_field_application BEFORE UPDATE OR DELETE ON field_change_applications
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();

-- Project-scoped, immutable design decisions, compared document sets and run evidence.
CREATE TABLE planning_approvals (
    project_id text NOT NULL, id text NOT NULL, branch_id text NOT NULL, context_id text NOT NULL,
    branch_version bigint NOT NULL, basis_id text, document jsonb NOT NULL,
    sequence bigint GENERATED ALWAYS AS IDENTITY, PRIMARY KEY(project_id,id),
    FOREIGN KEY(project_id,branch_id) REFERENCES branches,
    FOREIGN KEY(project_id,context_id) REFERENCES contexts,
    FOREIGN KEY(project_id,basis_id) REFERENCES impact_basis_versions
);
CREATE INDEX planning_approval_history ON planning_approvals(project_id,branch_id,sequence DESC);
CREATE TABLE as_built_mappings (
    project_id text NOT NULL, id text NOT NULL, branch_id text NOT NULL, context_id text NOT NULL,
    series_id text NOT NULL, supersedes_id text, document jsonb NOT NULL,
    sequence bigint GENERATED ALWAYS AS IDENTITY, PRIMARY KEY(project_id,id),
    FOREIGN KEY(project_id,branch_id) REFERENCES branches,
    FOREIGN KEY(project_id,context_id) REFERENCES contexts,
    FOREIGN KEY(project_id,supersedes_id) REFERENCES as_built_mappings
);
CREATE INDEX as_built_series ON as_built_mappings(project_id,branch_id,series_id,sequence DESC);
CREATE TABLE as_built_sources (
    project_id text NOT NULL, mapping_id text NOT NULL, source_id text NOT NULL, import_id text,
    PRIMARY KEY(project_id,mapping_id,source_id),
    FOREIGN KEY(project_id,mapping_id) REFERENCES as_built_mappings,
    FOREIGN KEY(project_id,source_id) REFERENCES source_versions,
    FOREIGN KEY(project_id,import_id) REFERENCES import_results
);
CREATE TABLE as_built_runs (
    project_id text NOT NULL, id text NOT NULL, branch_id text NOT NULL, actor text NOT NULL,
    context_id text NOT NULL, approval_id text NOT NULL, mapping_id text NOT NULL, basis_id text,
    pins jsonb NOT NULL, fingerprint jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    sequence bigint GENERATED ALWAYS AS IDENTITY, PRIMARY KEY(project_id,id),
    FOREIGN KEY(project_id,id) REFERENCES jobs, FOREIGN KEY(project_id,branch_id) REFERENCES branches,
    FOREIGN KEY(project_id,context_id) REFERENCES contexts,
    FOREIGN KEY(project_id,approval_id) REFERENCES planning_approvals,
    FOREIGN KEY(project_id,mapping_id) REFERENCES as_built_mappings,
    FOREIGN KEY(project_id,basis_id) REFERENCES impact_basis_versions
);
CREATE INDEX as_built_run_history ON as_built_runs(project_id,branch_id,sequence DESC);
CREATE TABLE as_built_approved_changes (
    project_id text NOT NULL, run_id text NOT NULL, field_id text NOT NULL, revision_id text NOT NULL,
    decision_id text NOT NULL, receipt_id text NOT NULL,
    PRIMARY KEY(project_id,run_id,field_id),
    FOREIGN KEY(project_id,run_id) REFERENCES as_built_runs,
    FOREIGN KEY(project_id,field_id,revision_id,decision_id) REFERENCES field_change_decisions,
    FOREIGN KEY(project_id,receipt_id) REFERENCES field_change_applications(project_id,receipt_id)
);
CREATE TABLE as_built_results (
    project_id text NOT NULL, run_id text NOT NULL, document jsonb NOT NULL,
    PRIMARY KEY(project_id,run_id), FOREIGN KEY(project_id,run_id) REFERENCES as_built_runs
);
CREATE TABLE as_built_finding_notes (
    project_id text NOT NULL, id text NOT NULL, run_id text NOT NULL, finding_id text NOT NULL,
    revision integer NOT NULL CHECK(revision > 0), document jsonb NOT NULL, PRIMARY KEY(project_id,id),
    UNIQUE(project_id,run_id,revision), FOREIGN KEY(project_id,run_id) REFERENCES as_built_results
);
DO $$
DECLARE item text;
BEGIN
    FOREACH item IN ARRAY ARRAY['planning_approvals','as_built_mappings','as_built_sources','as_built_runs','as_built_approved_changes','as_built_results','as_built_finding_notes'] LOOP
        EXECUTE format('CREATE TRIGGER immutable_version BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit()',item);
    END LOOP;
END $$;
