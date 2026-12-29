-- Solar records: file formats taken from sample files, DCR/ALMM proof for panels, module flash-test data,
-- the as-built map (which serial sits where), and the warranty register.

-- File formats: an import or export layout learned from a sample file (its column headings, each matched to a field).
CREATE TABLE doc_templates (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants(id),
    direction   text NOT NULL CHECK (direction IN ('import', 'export')),
    purpose     text NOT NULL,
    name        text NOT NULL,
    columns     jsonb NOT NULL,           -- [{heading, field}] in the sample's order; field '' = leave blank / ignore
    signature   text NOT NULL DEFAULT '', -- the sample's headings, normalised, to recognise the same layout next time
    sheet_title text NOT NULL DEFAULT '',
    is_default  boolean NOT NULL DEFAULT false,
    created_by  text NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, purpose, name)
);

-- Panels and inverters: ALMM listing, DCR, warranty terms.
ALTER TABLE items ADD COLUMN almm_model text NOT NULL DEFAULT '';
ALTER TABLE items ADD COLUMN almm_manufacturer text NOT NULL DEFAULT '';
ALTER TABLE items ADD COLUMN dcr boolean NOT NULL DEFAULT false;
ALTER TABLE items ADD COLUMN warranty_product_years integer NOT NULL DEFAULT 0 CHECK (warranty_product_years BETWEEN 0 AND 50);
ALTER TABLE items ADD COLUMN warranty_performance_years integer NOT NULL DEFAULT 0 CHECK (warranty_performance_years BETWEEN 0 AND 50);

-- Which scheme a solar project falls under decides whether its panels must be DCR; commissioning starts warranties.
ALTER TABLE projects ADD COLUMN scheme text NOT NULL DEFAULT 'none'
    CHECK (scheme IN ('none', 'net_metering', 'open_access', 'pm_surya_ghar', 'captive', 'utility'));
ALTER TABLE projects ADD COLUMN commissioned_on date;

-- A supplier's DCR declaration (or certificate) and the panel serials it covers.
CREATE TABLE dcr_declarations (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid NOT NULL REFERENCES tenants(id),
    number           text NOT NULL,
    item_code        text,
    cert_no          text NOT NULL,
    cert_date        date,
    module_maker     text NOT NULL DEFAULT '',
    cell_maker       text NOT NULL DEFAULT '',
    invoice_no       text NOT NULL DEFAULT '',
    receipt_id       uuid REFERENCES goods_receipts(id),
    serials          jsonb NOT NULL,
    note             text NOT NULL DEFAULT '',
    created_by       text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, number)
);

-- Module flash-test results from the manufacturer's list, one row per serial (latest import wins).
CREATE TABLE module_tests (
    tenant_id   uuid NOT NULL REFERENCES tenants(id),
    serial      text NOT NULL,
    pmax        numeric(10, 3) NOT NULL,
    voc         numeric(10, 3),
    isc         numeric(10, 3),
    vmp         numeric(10, 3),
    imp         numeric(10, 3),
    ff          numeric(8, 4),
    model       text NOT NULL DEFAULT '',
    source      text NOT NULL,           -- file name
    imported_by text NOT NULL,
    imported_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, serial)
);

-- As-built: the plant's layout (inverters, MPPTs, strings) and which serial sits in each place.
CREATE TABLE asbuilt_strings (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants(id),
    project_code  text NOT NULL,
    inverter      text NOT NULL,       -- label, e.g. INV-1
    mppt          integer NOT NULL CHECK (mppt > 0),
    string_no     integer NOT NULL CHECK (string_no > 0),
    modules       integer NOT NULL CHECK (modules BETWEEN 1 AND 60),
    UNIQUE (tenant_id, project_code, inverter, mppt, string_no),
    FOREIGN KEY (tenant_id, project_code) REFERENCES projects (tenant_id, code)
);
CREATE TABLE asbuilt_inverters (
    tenant_id     uuid NOT NULL REFERENCES tenants(id),
    project_code  text NOT NULL,
    inverter      text NOT NULL,
    serial        text,
    placed_by     text,
    placed_at     timestamptz,
    PRIMARY KEY (tenant_id, project_code, inverter),
    FOREIGN KEY (tenant_id, project_code) REFERENCES projects (tenant_id, code)
);
CREATE TABLE asbuilt_modules (
    tenant_id     uuid NOT NULL REFERENCES tenants(id),
    string_id     uuid NOT NULL REFERENCES asbuilt_strings(id) ON DELETE CASCADE,
    position      integer NOT NULL CHECK (position > 0),
    serial        text NOT NULL,
    placed_by     text NOT NULL,
    placed_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (string_id, position),
    UNIQUE (tenant_id, serial)
);
CREATE UNIQUE INDEX asbuilt_inverters_serial_idx ON asbuilt_inverters (tenant_id, serial) WHERE serial IS NOT NULL;

-- Warranty claims against an installed serial.
CREATE TABLE warranty_claims (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants(id),
    number        text NOT NULL,
    serial        text NOT NULL,
    project_code  text NOT NULL,
    raised_on     date NOT NULL,
    fault         text NOT NULL,
    status        text NOT NULL CHECK (status IN ('open', 'with_maker', 'replaced', 'repaired', 'rejected', 'closed')),
    maker_ref     text NOT NULL DEFAULT '',
    replacement   text,
    history       jsonb NOT NULL DEFAULT '[]',
    created_by    text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, number),
    FOREIGN KEY (tenant_id, project_code) REFERENCES projects (tenant_id, code)
);

CREATE TRIGGER dcr_declarations_guard BEFORE UPDATE OR DELETE ON dcr_declarations FOR EACH ROW EXECUTE FUNCTION supply_record_guard();

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['doc_templates', 'dcr_declarations', 'module_tests', 'asbuilt_strings', 'asbuilt_inverters',
                             'asbuilt_modules', 'warranty_claims'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'', true)::uuid) '
                       'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true)::uuid)', t);
    END LOOP;
END $$;
GRANT SELECT, INSERT, UPDATE, DELETE ON doc_templates, module_tests, asbuilt_strings, asbuilt_inverters, asbuilt_modules TO enersynvra_app;
GRANT SELECT, INSERT ON dcr_declarations TO enersynvra_app;
GRANT SELECT, INSERT, UPDATE ON warranty_claims TO enersynvra_app;
