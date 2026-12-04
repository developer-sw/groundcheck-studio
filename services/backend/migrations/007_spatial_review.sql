-- Keep immutable branch membership even when only the criteria (not the scene) change.
CREATE TABLE branch_review_contexts (
    project_id text, branch_id text, context_id text,
    PRIMARY KEY (project_id,branch_id,context_id),
    FOREIGN KEY (project_id,branch_id) REFERENCES branches,
    FOREIGN KEY (project_id,context_id) REFERENCES contexts
);
INSERT INTO branch_review_contexts
    SELECT project_id,branch_id,active_review_context_id FROM branches
    UNION SELECT project_id,branch_id,base_review_context_id FROM change_sets
    UNION SELECT e.project_id,c.branch_id,e.review_context_id FROM events e JOIN change_sets c USING(project_id,change_set_id);
-- Before branch creation was exposed, a project had just one branch. Its other
-- non-preview contexts are immutable requirement/catalog activations on that branch.
INSERT INTO branch_review_contexts
    SELECT c.project_id,b.branch_id,c.review_context_id FROM contexts c JOIN branches b USING(project_id)
    WHERE NOT EXISTS(SELECT 1 FROM branches other WHERE other.project_id=b.project_id AND other.branch_id<>b.branch_id)
      AND NOT EXISTS(SELECT 1 FROM previews p WHERE p.project_id=c.project_id AND p.candidate_context_id=c.review_context_id)
    ON CONFLICT DO NOTHING;
CREATE FUNCTION remember_review_context() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO branch_review_contexts VALUES(NEW.project_id,NEW.branch_id,NEW.active_review_context_id)
      ON CONFLICT DO NOTHING;
    RETURN NEW;
END;
$$;
CREATE TRIGGER remember_review_context AFTER INSERT OR UPDATE OF active_review_context_id ON branches
    FOR EACH ROW EXECUTE FUNCTION remember_review_context();

CREATE TABLE spatial_runs (
    project_id text, id text, kind text NOT NULL CHECK(kind IN ('spatial_check','quantity')),
    branch_id text NOT NULL, context_id text NOT NULL, baseline_id text, actor text NOT NULL,
    fingerprint jsonb NOT NULL, sequence bigint GENERATED ALWAYS AS IDENTITY,
    PRIMARY KEY(project_id,id),
    FOREIGN KEY(project_id,id) REFERENCES jobs,
    FOREIGN KEY(project_id,branch_id) REFERENCES branches,
    FOREIGN KEY(project_id,context_id) REFERENCES contexts,
    FOREIGN KEY(project_id,baseline_id) REFERENCES contexts
);
CREATE INDEX spatial_run_history ON spatial_runs(project_id,branch_id,kind,sequence DESC);
CREATE TABLE spatial_results (
    project_id text, run_id text, document jsonb NOT NULL,
    PRIMARY KEY(project_id,run_id), FOREIGN KEY(project_id,run_id) REFERENCES spatial_runs
);
CREATE TABLE spatial_issues (
    project_id text, id text, branch_id text NOT NULL, context_id text NOT NULL, run_id text,
    document jsonb NOT NULL, sequence bigint GENERATED ALWAYS AS IDENTITY,
    PRIMARY KEY(project_id,id), FOREIGN KEY(project_id,branch_id) REFERENCES branches,
    FOREIGN KEY(project_id,context_id) REFERENCES contexts, FOREIGN KEY(project_id,run_id) REFERENCES spatial_results
);
CREATE INDEX spatial_issue_history ON spatial_issues(project_id,branch_id,sequence DESC);
CREATE TABLE issue_decisions (
    project_id text, issue_id text, sequence bigint GENERATED ALWAYS AS IDENTITY,
    status text NOT NULL CHECK(status IN ('open','acknowledged','resolved','waived')),
    actor text NOT NULL, reason text, assignee text, updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(project_id,issue_id,sequence), FOREIGN KEY(project_id,issue_id) REFERENCES spatial_issues
);
