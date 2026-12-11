-- Integration timeline is independent of the original Apply receipt sequence.
CREATE TABLE activity_heads (
    project_id text PRIMARY KEY REFERENCES projects, last_sequence bigint NOT NULL
);
CREATE TABLE activity_events (
    project_id text NOT NULL REFERENCES projects, sequence bigint NOT NULL,
    event_type text NOT NULL, resource_id text NOT NULL, context_id text,
    created_at timestamptz NOT NULL, PRIMARY KEY(project_id,sequence)
);
CREATE INDEX activity_resource ON activity_events(project_id,resource_id,sequence);
CREATE TABLE project_clone_inputs (
    project_id text NOT NULL, job_id text NOT NULL, actor text NOT NULL,
    name text NOT NULL, target_id text NOT NULL UNIQUE,
    PRIMARY KEY(project_id,job_id), FOREIGN KEY(project_id,job_id) REFERENCES jobs
);

-- Older jobs did not record a creation timestamp. Observe their current state
-- at upgrade time without manufacturing historical lifecycle transitions.
INSERT INTO activity_events(project_id,sequence,event_type,resource_id,context_id,created_at)
SELECT project_id,row_number() OVER(PARTITION BY project_id ORDER BY stamp,kind,id),kind,id,cid,stamp
FROM (
    SELECT project_id,created_at AS stamp,'scene.applied' AS kind,change_set_id AS id,review_context_id AS cid FROM events
    UNION ALL
    SELECT project_id,transaction_timestamp(),'job.observed.'||status,job_id,review_context_id FROM jobs
) records;
INSERT INTO activity_heads SELECT project_id,max(sequence) FROM activity_events GROUP BY project_id;

CREATE FUNCTION append_activity(p text, kind text, resource text, cid text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE seq bigint;
BEGIN
    INSERT INTO activity_heads VALUES(p,1) ON CONFLICT(project_id) DO UPDATE
        SET last_sequence=activity_heads.last_sequence+1 RETURNING last_sequence INTO seq;
    INSERT INTO activity_events VALUES(p,seq,kind,resource,cid,clock_timestamp());
END $$;
CREATE FUNCTION record_job_activity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='INSERT' OR (OLD.status,OLD.attempt) IS DISTINCT FROM (NEW.status,NEW.attempt) THEN
        PERFORM append_activity(NEW.project_id,'job.'||NEW.status,NEW.job_id,NEW.review_context_id);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER job_activity AFTER INSERT OR UPDATE OF status,attempt ON jobs
    FOR EACH ROW EXECUTE FUNCTION record_job_activity();
CREATE FUNCTION record_scene_activity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM append_activity(NEW.project_id,'scene.applied',NEW.change_set_id,NEW.review_context_id);
    RETURN NEW;
END $$;
CREATE TRIGGER scene_activity AFTER INSERT ON events FOR EACH ROW EXECUTE FUNCTION record_scene_activity();
