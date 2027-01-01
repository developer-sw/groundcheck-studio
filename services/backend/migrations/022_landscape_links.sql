-- Only new, explicit decisions and their descendants are written here.
-- Legacy receipts and issued snapshots are resolved read-only at their exact scope.
CREATE TABLE landscape_links (
    project_id text NOT NULL,
    branch_id text NOT NULL,
    context_id text NOT NULL,
    from_branch_id text NOT NULL,
    from_context_id text NOT NULL,
    operation text NOT NULL CHECK (operation IN ('connect', 'disconnect', 'inherit')),
    basis jsonb NOT NULL CHECK (jsonb_typeof(basis)='object'),
    actor text,
    reason text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (project_id, branch_id, context_id),
    FOREIGN KEY (project_id, branch_id, context_id) REFERENCES branch_review_contexts,
    FOREIGN KEY (project_id, from_branch_id, from_context_id) REFERENCES branch_review_contexts,
    CHECK (operation='inherit' OR (actor IS NOT NULL AND reason IS NOT NULL AND btrim(reason)<>''))
);
CREATE TRIGGER immutable_landscape_link BEFORE UPDATE OR DELETE ON landscape_links
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();

CREATE INDEX landscape_context_lookup ON branch_review_contexts(project_id, context_id, branch_id);
CREATE INDEX landscape_issued_basis ON export_runs(project_id, branch_id, context_id)
    WHERE snapshot ? 'detail_manifest' OR snapshot ? 'tree_report';
