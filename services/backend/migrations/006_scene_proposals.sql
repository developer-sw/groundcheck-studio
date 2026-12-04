CREATE TABLE proposal_runs (
    project_id text, id text, actor text NOT NULL, branch_id text NOT NULL,
    request jsonb NOT NULL, snapshot jsonb NOT NULL, source_ids text[] NOT NULL,
    fingerprint jsonb NOT NULL,
    PRIMARY KEY (project_id,id),
    FOREIGN KEY (project_id,id) REFERENCES jobs,
    FOREIGN KEY (project_id,branch_id) REFERENCES branches
);

CREATE TABLE scene_proposals (
    project_id text, id text, run_id text NOT NULL, parent_id text, change_set_id text,
    actor text NOT NULL, document jsonb NOT NULL,
    PRIMARY KEY (project_id,id),
    FOREIGN KEY (project_id,run_id) REFERENCES proposal_runs,
    FOREIGN KEY (project_id,parent_id) REFERENCES scene_proposals,
    FOREIGN KEY (project_id,change_set_id) REFERENCES change_sets,
    UNIQUE (project_id,parent_id),
    UNIQUE (project_id,change_set_id),
    CHECK ((parent_id IS NULL) = (id = run_id))
);
