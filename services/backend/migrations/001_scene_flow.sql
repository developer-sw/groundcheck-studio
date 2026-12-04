CREATE EXTENSION IF NOT EXISTS postgis WITH SCHEMA public;

CREATE TABLE projects (
    project_id text PRIMARY KEY,
    document jsonb NOT NULL,
    event_sequence bigint NOT NULL DEFAULT 0
);
CREATE TABLE memberships (
    project_id text REFERENCES projects,
    user_id text NOT NULL,
    role text NOT NULL CHECK (role IN ('owner','editor','reviewer','viewer')),
    PRIMARY KEY (project_id,user_id)
);
CREATE TABLE frames (project_id text REFERENCES projects, id text, document jsonb NOT NULL, PRIMARY KEY (project_id,id));
CREATE TABLE requirement_sets (project_id text REFERENCES projects, id text, document jsonb NOT NULL, PRIMARY KEY (project_id,id));
CREATE TABLE rule_packs (project_id text REFERENCES projects, id text, document jsonb NOT NULL, PRIMARY KEY (project_id,id));
CREATE TABLE catalogs (project_id text REFERENCES projects, id text, document jsonb NOT NULL, PRIMARY KEY (project_id,id));
CREATE TABLE source_manifests (project_id text REFERENCES projects, id text, document jsonb NOT NULL, PRIMARY KEY (project_id,id));
CREATE TABLE analysis_profiles (project_id text REFERENCES projects, id text, document jsonb NOT NULL, PRIMARY KEY (project_id,id));
CREATE TABLE source_versions (project_id text REFERENCES projects, id text, document jsonb NOT NULL, PRIMARY KEY (project_id,id));
CREATE TABLE evidence (
    project_id text, id text, source_version_id text NOT NULL, document jsonb NOT NULL,
    PRIMARY KEY (project_id,id), FOREIGN KEY (project_id,source_version_id) REFERENCES source_versions
);
CREATE TABLE scenes (
    project_id text REFERENCES projects, scene_revision_id text,
    parent_revision_id text, frame_version_id text NOT NULL,
    schema_version text NOT NULL, synthetic boolean NOT NULL,
    PRIMARY KEY (project_id,scene_revision_id),
    FOREIGN KEY (project_id,parent_revision_id) REFERENCES scenes,
    FOREIGN KEY (project_id,frame_version_id) REFERENCES frames
);
CREATE TABLE entity_versions (
    project_id text REFERENCES projects, entity_id text, version_id uuid,
    shape geometry NOT NULL CHECK (ST_SRID(shape)=0 AND ST_IsValid(shape) AND NOT ST_IsEmpty(shape)
        AND GeometryType(shape) IN ('POINT','LINESTRING','POLYGON')),
    attributes jsonb NOT NULL CHECK (NOT attributes ? 'geometry' AND attributes->>'entity_id'=entity_id),
    PRIMARY KEY (project_id,entity_id,version_id)
);
CREATE INDEX entity_shape_idx ON entity_versions USING gist(shape);
CREATE TABLE scene_entities (
    project_id text, scene_revision_id text, entity_id text, version_id uuid NOT NULL, ordinal int NOT NULL,
    PRIMARY KEY (project_id,scene_revision_id,entity_id),
    UNIQUE (project_id,scene_revision_id,ordinal),
    FOREIGN KEY (project_id,scene_revision_id) REFERENCES scenes,
    FOREIGN KEY (project_id,entity_id,version_id) REFERENCES entity_versions
);
CREATE TABLE contexts (
    project_id text, review_context_id text, scene_revision_id text NOT NULL,
    requirement_set_version_id text NOT NULL, rule_pack_version_id text NOT NULL, catalog_version_id text NOT NULL,
    source_manifest_version_id text NOT NULL, analysis_profile_version_id text NOT NULL,
    PRIMARY KEY (project_id,review_context_id),
    UNIQUE (project_id,review_context_id,scene_revision_id),
    FOREIGN KEY (project_id,scene_revision_id) REFERENCES scenes,
    FOREIGN KEY (project_id,requirement_set_version_id) REFERENCES requirement_sets,
    FOREIGN KEY (project_id,rule_pack_version_id) REFERENCES rule_packs,
    FOREIGN KEY (project_id,catalog_version_id) REFERENCES catalogs,
    FOREIGN KEY (project_id,source_manifest_version_id) REFERENCES source_manifests,
    FOREIGN KEY (project_id,analysis_profile_version_id) REFERENCES analysis_profiles
);
CREATE TABLE branches (
    project_id text, branch_id text, name text NOT NULL, head_revision_id text NOT NULL,
    active_review_context_id text NOT NULL, branch_version bigint NOT NULL CHECK(branch_version >= 1),
    PRIMARY KEY (project_id,branch_id),
    FOREIGN KEY (project_id,active_review_context_id,head_revision_id) REFERENCES contexts(project_id,review_context_id,scene_revision_id)
);
CREATE TABLE change_sets (
    project_id text, change_set_id text, branch_id text NOT NULL, base_review_context_id text NOT NULL,
    base_scene_revision_id text NOT NULL, document jsonb NOT NULL,
    PRIMARY KEY (project_id,change_set_id),
    FOREIGN KEY (project_id,branch_id) REFERENCES branches,
    FOREIGN KEY (project_id,base_review_context_id,base_scene_revision_id) REFERENCES contexts(project_id,review_context_id,scene_revision_id)
);
CREATE TABLE previews (
    project_id text, preview_id text, change_set_id text NOT NULL, document jsonb NOT NULL,
    candidate_context_id text NOT NULL, candidate_scene_id text NOT NULL,
    PRIMARY KEY (project_id,preview_id),
    FOREIGN KEY (project_id,change_set_id) REFERENCES change_sets,
    FOREIGN KEY (project_id,candidate_context_id,candidate_scene_id) REFERENCES contexts(project_id,review_context_id,scene_revision_id)
);
CREATE TABLE command_receipts (
    project_id text, actor text, operation text, key text, request_sha256 char(64) NOT NULL, response jsonb NOT NULL,
    PRIMARY KEY (project_id,actor,operation,key), FOREIGN KEY (project_id) REFERENCES projects
);
CREATE TABLE events (
    project_id text, sequence bigint, review_context_id text NOT NULL, change_set_id text NOT NULL,
    actor text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id,sequence),
    FOREIGN KEY (project_id,review_context_id) REFERENCES contexts,
    FOREIGN KEY (project_id,change_set_id) REFERENCES change_sets
);
CREATE TABLE jobs (
    project_id text, job_id text, review_context_id text NOT NULL,
    kind text NOT NULL, status text NOT NULL CHECK (status IN ('queued','running','succeeded','failed','cancelled')),
    attempt int NOT NULL DEFAULT 0, lease_token uuid, lease_until timestamptz, error_code text,
    PRIMARY KEY (project_id,job_id), FOREIGN KEY (project_id,review_context_id) REFERENCES contexts
);
CREATE INDEX jobs_claim_idx ON jobs(kind,status,lease_until);

