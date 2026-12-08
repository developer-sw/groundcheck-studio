-- Review conversations extend the existing E07 issues. Each row is an immutable entry.
CREATE TABLE issue_comments (
    project_id text NOT NULL, issue_id text NOT NULL, id text NOT NULL,
    document jsonb NOT NULL, sequence bigint GENERATED ALWAYS AS IDENTITY,
    PRIMARY KEY(project_id, id), FOREIGN KEY(project_id,issue_id) REFERENCES spatial_issues
);
CREATE INDEX issue_comments_order ON issue_comments(project_id,issue_id,sequence);
CREATE TABLE issue_comment_receipts (
    project_id text NOT NULL, issue_id text NOT NULL, receipt_id text NOT NULL, actor text NOT NULL,
    sequence bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    FOREIGN KEY(project_id,issue_id) REFERENCES spatial_issues
);
CREATE TABLE review_requests (
    project_id text NOT NULL, id text NOT NULL, branch_id text NOT NULL, context_id text NOT NULL,
    document jsonb NOT NULL, PRIMARY KEY(project_id,id),
    FOREIGN KEY(project_id,branch_id) REFERENCES branches, FOREIGN KEY(project_id,context_id) REFERENCES contexts
);
CREATE TABLE merge_inputs (
    project_id text NOT NULL, change_set_id text NOT NULL, source_branch_id text NOT NULL,
    source_version bigint NOT NULL, source_context_id text NOT NULL, target_version bigint NOT NULL,
    base_context_id text NOT NULL, PRIMARY KEY(project_id,change_set_id),
    FOREIGN KEY(project_id,change_set_id) REFERENCES change_sets,
    FOREIGN KEY(project_id,source_branch_id) REFERENCES branches
);
CREATE TABLE export_runs (
    project_id text NOT NULL, id text NOT NULL, actor text NOT NULL, branch_id text NOT NULL,
    context_id text NOT NULL, snapshot jsonb NOT NULL, fingerprint jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(), sequence bigint GENERATED ALWAYS AS IDENTITY,
    PRIMARY KEY(project_id,id), FOREIGN KEY(project_id,id) REFERENCES jobs,
    FOREIGN KEY(project_id,branch_id) REFERENCES branches, FOREIGN KEY(project_id,context_id) REFERENCES contexts
);
CREATE INDEX export_history ON export_runs(project_id,branch_id,sequence DESC);
CREATE TABLE export_artifacts (
    project_id text NOT NULL, id text NOT NULL, document jsonb NOT NULL,
    PRIMARY KEY(project_id,id), FOREIGN KEY(project_id,id) REFERENCES export_runs
);
CREATE TABLE artifact_tickets (
    project_id text NOT NULL, artifact_id text NOT NULL, actor text NOT NULL, ticket uuid NOT NULL,
    expires_at timestamptz NOT NULL, PRIMARY KEY(project_id,ticket),
    FOREIGN KEY(project_id,artifact_id) REFERENCES export_artifacts
);
DO $$
DECLARE item text;
BEGIN
    FOREACH item IN ARRAY ARRAY['issue_comments','review_requests','merge_inputs','export_runs','export_artifacts'] LOOP
        EXECUTE format('CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit()',item);
    END LOOP;
END $$;
