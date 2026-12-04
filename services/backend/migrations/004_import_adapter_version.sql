-- All fingerprints created by the original import pipeline used adapter_version=1.
-- Preserve those fingerprints, receipts, evidence and immutable result documents.
ALTER TABLE import_inputs ADD COLUMN adapter_version integer NOT NULL DEFAULT 1
    CHECK (adapter_version >= 1);
