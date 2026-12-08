-- CAD display and conversion provenance are independent of editable scene geometry.
CREATE TABLE cad_definition_sets (
    project_id text NOT NULL, source_id text NOT NULL, reader_version integer NOT NULL,
    sha256 char(64) NOT NULL, storage_key text NOT NULL, reference_graph jsonb NOT NULL,
    PRIMARY KEY(project_id, source_id, reader_version),
    FOREIGN KEY(project_id, source_id) REFERENCES source_versions
);
CREATE TABLE cad_conversions (
    project_id text NOT NULL, id text NOT NULL, original_id text NOT NULL, derived_id text NOT NULL,
    document jsonb NOT NULL,
    PRIMARY KEY(project_id, id),
    FOREIGN KEY(project_id, original_id) REFERENCES source_versions,
    FOREIGN KEY(project_id, derived_id) REFERENCES source_versions
);
CREATE TABLE cad_bundles (
    project_id text NOT NULL REFERENCES projects, id text NOT NULL, document jsonb NOT NULL,
    PRIMARY KEY(project_id,id)
);
CREATE TABLE cad_bundle_members (
    project_id text NOT NULL, bundle_id text NOT NULL, source_id text NOT NULL,
    import_id text NOT NULL, conversion_id text, calibration_id text,
    PRIMARY KEY(project_id,bundle_id,source_id),
    FOREIGN KEY(project_id,bundle_id) REFERENCES cad_bundles,
    FOREIGN KEY(project_id,source_id) REFERENCES source_versions,
    FOREIGN KEY(project_id,import_id) REFERENCES import_results,
    FOREIGN KEY(project_id,conversion_id) REFERENCES cad_conversions,
    FOREIGN KEY(project_id,calibration_id) REFERENCES calibrations
);
