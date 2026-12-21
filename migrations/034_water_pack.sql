-- The water treatment pack, and the base for control panels.
--
-- * An opportunity, design and project says what it is for: solar, water treatment or control panels. Water is sized in
--   KLD (kilolitres a day) rather than kWp.
-- * Bill of materials templates per product type (RO plant, STP, ETP, softener, a control panel...), with quantities that
--   scale with capacity. A water or panel design starts from one; a project without a design can start its materials list
--   from one.
-- * Pollution Control Board consents (CTE, CTO, renewals, hazardous waste authorisation, groundwater NOC) tracked per
--   project with their validity, so renewals are not missed.

ALTER TABLE opportunities ADD COLUMN kind text NOT NULL DEFAULT 'solar' CHECK (kind IN ('solar', 'water', 'panels'));
ALTER TABLE opportunities ADD COLUMN capacity_kld numeric(12, 2) CHECK (capacity_kld IS NULL OR capacity_kld > 0);
ALTER TABLE opportunities ADD CONSTRAINT opportunities_capacity_by_kind
    CHECK ((kind = 'solar' AND capacity_kwp > 0) OR (kind = 'water' AND capacity_kld IS NOT NULL) OR kind = 'panels');

ALTER TABLE designs ADD COLUMN kind text NOT NULL DEFAULT 'solar' CHECK (kind IN ('solar', 'water', 'panels'));

ALTER TABLE projects ADD COLUMN kind text NOT NULL DEFAULT 'solar' CHECK (kind IN ('solar', 'water', 'panels'));
ALTER TABLE projects ADD COLUMN capacity_kld numeric(12, 2);

CREATE TABLE bom_templates (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants(id),
    kind          text NOT NULL CHECK (kind IN ('water', 'panels', 'solar')),
    name          text NOT NULL CHECK (length(trim(name)) >= 3),
    description   text NOT NULL DEFAULT '',
    process       text,                                 -- water: ro, stp, etp, wtp, softener
    min_capacity  numeric(12, 2),                       -- the range it is meant for (KLD for water, sets for panels)
    max_capacity  numeric(12, 2),
    lines         jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{item_code, basis: fixed|per_kld|per_m3h|per_set, qty, round_up, note}]
    active        boolean NOT NULL DEFAULT true,
    created_by    text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_by    text,
    updated_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, name)
);

CREATE TABLE consents (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      uuid NOT NULL REFERENCES tenants(id),
    project_code   text NOT NULL,
    consent_type   text NOT NULL CHECK (consent_type IN ('cte', 'cto', 'cto_renewal', 'hazardous_waste', 'groundwater_noc', 'other')),
    authority      text NOT NULL DEFAULT '',
    reference      text NOT NULL DEFAULT '',            -- application or consent number
    status         text NOT NULL DEFAULT 'to_apply' CHECK (status IN ('to_apply', 'applied', 'granted', 'rejected', 'surrendered')),
    applied_on     date,
    granted_on     date,
    valid_till     date,
    renew_days     integer NOT NULL DEFAULT 90 CHECK (renew_days BETWEEN 0 AND 365),   -- start the renewal this many days before expiry
    conditions     text NOT NULL DEFAULT '',
    note           text NOT NULL DEFAULT '',
    created_by     text NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_by     text,
    updated_at     timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, project_code) REFERENCES projects (tenant_id, code),
    CHECK (status <> 'granted' OR granted_on IS NOT NULL),
    CHECK (valid_till IS NULL OR granted_on IS NULL OR valid_till >= granted_on)
);
CREATE INDEX consents_project_idx ON consents (tenant_id, project_code);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['bom_templates', 'consents'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'', true)::uuid) '
            'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true)::uuid)', t);
    END LOOP;
END $$;
GRANT SELECT, INSERT, UPDATE ON bom_templates, consents TO enersynvra_app;
