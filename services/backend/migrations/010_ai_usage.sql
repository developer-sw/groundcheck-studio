-- One shared account guard across every project, process and worker.
CREATE TABLE ai_budget_guard (id integer PRIMARY KEY CHECK (id = 1));
INSERT INTO ai_budget_guard VALUES (1);

CREATE TABLE ai_usage_runs (
  project_id text NOT NULL, job_id text NOT NULL,
  provider text NOT NULL CHECK (provider IN ('openai','anthropic')),
  requested_model text NOT NULL, actual_model text, input_sha256 text NOT NULL, wire_sha256 text NOT NULL,
  state text NOT NULL CHECK (state IN ('reserved','unresolved','estimated','unpriced','released','reconciled')),
  reserved_usd numeric NOT NULL CHECK (reserved_usd >= 0),
  cost_usd numeric CHECK (cost_usd >= 0), pricing jsonb, usage jsonb,
  provider_request_id text, error_code text, started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  finished_at timestamptz, reconciliation_ref text,
  PRIMARY KEY(project_id,job_id), FOREIGN KEY(project_id,job_id) REFERENCES jobs(project_id,job_id)
);
CREATE INDEX ai_usage_account ON ai_usage_runs(provider,state);
CREATE INDEX ai_usage_input ON ai_usage_runs(project_id,input_sha256);
