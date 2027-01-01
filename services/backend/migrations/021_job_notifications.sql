-- Hints only. PostgreSQL delivers NOTIFY at commit and discards it on rollback.
-- Do not publish job identifiers or business data on database-wide channels.
CREATE FUNCTION studio_signal_job() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.status = NEW.status THEN
        RETURN NEW;
    END IF;
    IF NEW.status = 'queued' THEN
        PERFORM pg_notify('studio_job_ready', '');
    ELSIF NEW.status IN ('succeeded', 'failed', 'cancelled') THEN
        PERFORM pg_notify(
            'studio_done_' || left(encode(sha256(convert_to(
                NEW.project_id || '/' || NEW.job_id, 'UTF8')), 'hex'), 40), '');
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER studio_job_notification
AFTER INSERT OR UPDATE OF status ON jobs
FOR EACH ROW EXECUTE FUNCTION studio_signal_job();
