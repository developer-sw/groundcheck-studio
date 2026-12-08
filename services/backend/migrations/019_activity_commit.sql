-- Allocate project event cursors during commit. A transaction can materialize
-- many candidate jobs before it rechecks the parent lease. Holding the shared
-- project counter throughout that work would block independent cancellations.
DROP TRIGGER job_activity ON jobs;
CREATE CONSTRAINT TRIGGER job_activity AFTER INSERT OR UPDATE OF status,attempt ON jobs
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION record_job_activity();

DROP TRIGGER scene_activity ON events;
CREATE CONSTRAINT TRIGGER scene_activity AFTER INSERT ON events
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION record_scene_activity();
