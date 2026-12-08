-- Retry and lease recovery replace the live queue state. Retain the transitions
-- for local generations without changing another worker kind's audit or leases.
CREATE TABLE generation_attempt_events (
    project_id text NOT NULL, run_id text NOT NULL, sequence bigint GENERATED ALWAYS AS IDENTITY,
    attempt integer NOT NULL CHECK (attempt >= 0),
    status text NOT NULL CHECK (status IN ('queued','running','failed','succeeded','cancelled','expired')),
    error_code text, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(project_id, run_id, sequence),
    FOREIGN KEY(project_id,run_id) REFERENCES generation_runs
);
CREATE TRIGGER immutable_generation_attempt BEFORE UPDATE OR DELETE ON generation_attempt_events
    FOR EACH ROW EXECUTE FUNCTION reject_business_version_edit();

-- An installation already running generation jobs can attest only to their
-- current state. Do not invent previous attempts or their error codes.
INSERT INTO generation_attempt_events(project_id,run_id,attempt,status,error_code)
    SELECT r.project_id,r.id,j.attempt,j.status,j.error_code FROM generation_runs r
    JOIN jobs j ON j.project_id=r.project_id AND j.job_id=r.id;

CREATE FUNCTION record_generation_start() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO generation_attempt_events(project_id,run_id,attempt,status)
        VALUES (NEW.project_id,NEW.id,0,'queued');
    RETURN NEW;
END $$;
CREATE TRIGGER record_generation_start AFTER INSERT ON generation_runs
    FOR EACH ROW EXECUTE FUNCTION record_generation_start();

CREATE FUNCTION record_generation_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status='running' AND NEW.status='running' AND NEW.attempt>OLD.attempt THEN
        INSERT INTO generation_attempt_events(project_id,run_id,attempt,status,error_code)
            VALUES (NEW.project_id,NEW.job_id,OLD.attempt,'expired','LEASE_EXPIRED');
    END IF;
    INSERT INTO generation_attempt_events(project_id,run_id,attempt,status,error_code)
        VALUES (NEW.project_id,NEW.job_id,NEW.attempt,NEW.status,NEW.error_code);
    RETURN NEW;
END $$;
CREATE TRIGGER record_generation_transition AFTER UPDATE OF status,attempt ON jobs
    FOR EACH ROW WHEN (NEW.kind='alternative_generation' AND
        (OLD.status IS DISTINCT FROM NEW.status OR OLD.attempt IS DISTINCT FROM NEW.attempt))
    EXECUTE FUNCTION record_generation_transition();
