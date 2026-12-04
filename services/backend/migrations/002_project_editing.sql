CREATE TABLE accounts (user_id text PRIMARY KEY);
INSERT INTO accounts SELECT DISTINCT user_id FROM memberships;
INSERT INTO accounts VALUES ('local-editor'), ('local-viewer'), ('local-reviewer')
    ON CONFLICT DO NOTHING;
CREATE TABLE project_creations (
    actor text REFERENCES accounts, key text, request_sha256 char(64) NOT NULL,
    project_id text NOT NULL REFERENCES projects, response jsonb NOT NULL,
    PRIMARY KEY (actor, key)
);
CREATE TABLE undo_proposals (
    project_id text, change_set_id text, target_change_set_id text NOT NULL, actor text NOT NULL,
    PRIMARY KEY (project_id, change_set_id),
    FOREIGN KEY (project_id, change_set_id) REFERENCES change_sets,
    FOREIGN KEY (project_id, target_change_set_id) REFERENCES change_sets
);
CREATE INDEX undo_proposals_target ON undo_proposals(project_id, target_change_set_id);
