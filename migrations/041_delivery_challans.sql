-- Delivery challans and e-way bill details for material leaving the store or a site:
-- issues to site, returns to the store and transfers between sites.

-- Where a site is, for the challan and the e-way bill (PIN code and distance decide validity).
ALTER TABLE projects ADD COLUMN site_address text NOT NULL DEFAULT '';
ALTER TABLE projects ADD COLUMN site_pin text NOT NULL DEFAULT '' CHECK (site_pin = '' OR site_pin ~ '^[1-9][0-9]{5}$');
ALTER TABLE projects ADD COLUMN site_distance_km integer CHECK (site_distance_km IS NULL OR site_distance_km BETWEEN 1 AND 4000);

CREATE TABLE delivery_challans (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         uuid NOT NULL REFERENCES tenants(id),
    number            text NOT NULL,
    kind              text NOT NULL CHECK (kind IN ('issue', 'return', 'transfer')),
    ref_id            uuid NOT NULL,             -- the issue or the site move it documents
    ref_number        text NOT NULL,
    project_code      text NOT NULL,
    challan_date      date NOT NULL,
    reason            text NOT NULL CHECK (reason IN ('own_use', 'supply', 'job_work', 'others')),
    from_party        jsonb NOT NULL,            -- {name, gstin, address, place, pin, state, state_code}
    to_party          jsonb NOT NULL,
    lines             jsonb NOT NULL,            -- [{item_code, name, hsn, unit, uqc, qty, value, gst_rate, serials}]
    taxable_value     numeric(18, 2) NOT NULL,
    tax_value         numeric(18, 2) NOT NULL DEFAULT 0,
    consignment_value numeric(18, 2) NOT NULL,
    inter_state       boolean NOT NULL,
    ewb_required      boolean NOT NULL,
    ewb_limit         numeric(18, 2) NOT NULL,
    trans_mode        text NOT NULL DEFAULT 'road' CHECK (trans_mode IN ('road', 'rail', 'air', 'ship')),
    vehicle_no        text NOT NULL DEFAULT '',
    odc               boolean NOT NULL DEFAULT false,
    transporter_name  text NOT NULL DEFAULT '',
    transporter_id    text NOT NULL DEFAULT '',
    trans_doc_no      text NOT NULL DEFAULT '',
    trans_doc_date    date,
    distance_km       integer CHECK (distance_km IS NULL OR distance_km BETWEEN 1 AND 4000),
    driver            text NOT NULL DEFAULT '',
    ewb_no            text,
    ewb_generated_at  timestamptz,
    ewb_valid_until   date,
    note              text NOT NULL DEFAULT '',
    created_by        text NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_by        text,
    updated_at        timestamptz,
    UNIQUE (tenant_id, number),
    UNIQUE (tenant_id, ref_id),
    CHECK (ewb_no IS NULL OR ewb_no ~ '^[0-9]{12}$'),
    FOREIGN KEY (tenant_id, project_code) REFERENCES projects (tenant_id, code)
);
CREATE UNIQUE INDEX delivery_challans_ewb_idx ON delivery_challans (tenant_id, ewb_no) WHERE ewb_no IS NOT NULL;

-- What was moved, from where to where, and its value never change once the challan exists; only the
-- transport details and the e-way bill number are filled in afterwards.
CREATE FUNCTION delivery_challan_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'delivery challans are kept for the record';
    END IF;
    IF NEW.number <> OLD.number OR NEW.kind <> OLD.kind OR NEW.ref_id <> OLD.ref_id OR NEW.lines <> OLD.lines
       OR NEW.from_party <> OLD.from_party OR NEW.to_party <> OLD.to_party OR NEW.taxable_value <> OLD.taxable_value
       OR NEW.consignment_value <> OLD.consignment_value OR NEW.challan_date <> OLD.challan_date THEN
        RAISE EXCEPTION 'a delivery challan keeps what was moved, between which places, and its value';
    END IF;
    IF OLD.ewb_no IS NOT NULL AND NEW.ewb_no IS DISTINCT FROM OLD.ewb_no THEN
        RAISE EXCEPTION 'the e-way bill number is recorded once';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER delivery_challans_guard BEFORE UPDATE OR DELETE ON delivery_challans FOR EACH ROW EXECUTE FUNCTION delivery_challan_guard();

ALTER TABLE delivery_challans ENABLE ROW LEVEL SECURITY;
ALTER TABLE delivery_challans FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON delivery_challans USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);
GRANT SELECT, INSERT, UPDATE ON delivery_challans TO enersynvra_app;
