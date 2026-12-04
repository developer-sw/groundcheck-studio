ALTER TABLE spatial_runs DROP CONSTRAINT spatial_runs_kind_check;
ALTER TABLE spatial_runs ADD COLUMN analyzer_key text;
ALTER TABLE spatial_runs ADD CONSTRAINT spatial_run_kind CHECK (
    (kind IN ('spatial_check','quantity') AND analyzer_key IS NULL) OR
    (kind='physical_analysis' AND analyzer_key IN ('soil_depth','walkability','shadow_screening','drainage_screening')
     AND analyzer_key IS NOT NULL)
);
CREATE TABLE specialist_reports (
    project_id text, source_id text, frame_id text NOT NULL, scene_id text NOT NULL,
    document jsonb NOT NULL, evidence_ids text[] NOT NULL,
    PRIMARY KEY (project_id,source_id),
    FOREIGN KEY (project_id,source_id) REFERENCES source_versions,
    FOREIGN KEY (project_id,frame_id) REFERENCES frames,
    FOREIGN KEY (project_id,scene_id) REFERENCES scenes
);
