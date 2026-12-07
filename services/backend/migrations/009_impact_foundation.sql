-- Spatial contexts retain their original six pins. Business inputs are independently versioned.
CREATE TABLE dependency_graph_versions (
    project_id text NOT NULL REFERENCES projects,
    id text NOT NULL,
    parent_id text,
    context_id text NOT NULL,
    manifest_id text NOT NULL,
    status text NOT NULL CHECK (status IN ('draft', 'published')),
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    PRIMARY KEY (project_id, id),
    FOREIGN KEY (project_id, parent_id) REFERENCES dependency_graph_versions,
    FOREIGN KEY (project_id, context_id) REFERENCES contexts,
    FOREIGN KEY (project_id, manifest_id) REFERENCES source_manifests,
    CHECK (parent_id IS DISTINCT FROM id)
);

CREATE TABLE dependency_edges (
    project_id text NOT NULL,
    graph_id text NOT NULL,
    id text NOT NULL,
    review_status text NOT NULL CHECK (review_status IN ('candidate', 'verified', 'rejected')),
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    PRIMARY KEY (project_id, graph_id, id),
    FOREIGN KEY (project_id, graph_id) REFERENCES dependency_graph_versions
);

CREATE TABLE data_provenance_versions (
    project_id text NOT NULL REFERENCES projects,
    id text NOT NULL,
    parent_id text,
    source_id text NOT NULL,
    evidence_id text NOT NULL,
    review_status text NOT NULL CHECK (review_status IN ('candidate', 'verified', 'rejected')),
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    PRIMARY KEY (project_id, id),
    FOREIGN KEY (project_id, parent_id) REFERENCES data_provenance_versions,
    FOREIGN KEY (project_id, source_id) REFERENCES source_versions,
    FOREIGN KEY (project_id, evidence_id) REFERENCES evidence,
    CHECK (parent_id IS DISTINCT FROM id)
);

CREATE TABLE landscape_records (
    project_id text NOT NULL REFERENCES projects,
    id text NOT NULL,
    context_id text NOT NULL,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    PRIMARY KEY (project_id, id),
    FOREIGN KEY (project_id, context_id) REFERENCES contexts
);

CREATE TABLE economic_input_versions (
    project_id text NOT NULL REFERENCES projects,
    id text NOT NULL,
    manifest_id text NOT NULL,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    PRIMARY KEY (project_id, id),
    FOREIGN KEY (project_id, manifest_id) REFERENCES source_manifests
);

CREATE TABLE impact_basis_versions (
    project_id text NOT NULL REFERENCES projects,
    id text NOT NULL,
    graph_id text NOT NULL,
    input_id text NOT NULL,
    manifest_id text NOT NULL,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    PRIMARY KEY (project_id, id),
    FOREIGN KEY (project_id, graph_id) REFERENCES dependency_graph_versions,
    FOREIGN KEY (project_id, input_id) REFERENCES economic_input_versions,
    FOREIGN KEY (project_id, manifest_id) REFERENCES source_manifests
);

ALTER TABLE branches ADD COLUMN active_impact_basis_version_id text;
ALTER TABLE branches ADD FOREIGN KEY (project_id, active_impact_basis_version_id)
    REFERENCES impact_basis_versions;

CREATE TABLE impact_basis_activations (
    project_id text NOT NULL,
    branch_id text NOT NULL,
    branch_version bigint NOT NULL CHECK (branch_version >= 1),
    previous_basis_id text,
    basis_id text,
    receipt_id text NOT NULL,
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    PRIMARY KEY (project_id, branch_id, branch_version),
    UNIQUE (project_id, receipt_id),
    FOREIGN KEY (project_id, branch_id) REFERENCES branches,
    FOREIGN KEY (project_id, previous_basis_id) REFERENCES impact_basis_versions,
    FOREIGN KEY (project_id, basis_id) REFERENCES impact_basis_versions
);

CREATE TABLE p1_data_packs (
    project_id text NOT NULL REFERENCES projects,
    id text NOT NULL,
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    PRIMARY KEY (project_id, id)
);

-- A later review, pack or change of policy must insert a new version, never revise history.
CREATE FUNCTION reject_business_version_edit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Business version records are immutable' USING ERRCODE='55000';
END;
$$;

CREATE TRIGGER immutable_graph BEFORE UPDATE OR DELETE ON dependency_graph_versions
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_edge BEFORE UPDATE OR DELETE ON dependency_edges
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_provenance BEFORE UPDATE OR DELETE ON data_provenance_versions
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_landscape_record BEFORE UPDATE OR DELETE ON landscape_records
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_economic_input BEFORE UPDATE OR DELETE ON economic_input_versions
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_basis BEFORE UPDATE OR DELETE ON impact_basis_versions
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_activation BEFORE UPDATE OR DELETE ON impact_basis_activations
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
CREATE TRIGGER immutable_pack BEFORE UPDATE OR DELETE ON p1_data_packs
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();
