-- Work orders: services and subcontracted work on a project (installation, civil, electrical, transport, testing),
-- ordered at rates per unit and paid on work measured at site, with a share held back as retention until handover.
--
--   work_orders          the order: vendor, lines with unit rates, GST, retention %, approval like a purchase order
--   work_measurements    work done, measured at site by one person and certified by another; then billed once

CREATE TABLE work_orders (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid NOT NULL REFERENCES tenants(id),
    number           text NOT NULL,
    project_code     text NOT NULL,
    vendor_id        uuid NOT NULL REFERENCES vendors(id),
    title            text NOT NULL CHECK (length(trim(title)) >= 5),
    scope            text NOT NULL DEFAULT '',
    lines            jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{id, description, unit, qty, rate, sac}]
    gst_rate         numeric(5, 2) NOT NULL DEFAULT 18 CHECK (gst_rate >= 0 AND gst_rate <= 28),
    retention_pct    numeric(5, 2) NOT NULL DEFAULT 10 CHECK (retention_pct >= 0 AND retention_pct <= 20),
    tds_nature       text,
    taxable          numeric(18, 2) NOT NULL DEFAULT 0 CHECK (taxable >= 0),
    start_on         date,
    finish_on        date,
    terms            text NOT NULL DEFAULT '',
    status           text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'pending_approval', 'approved', 'closed', 'cancelled')),
    return_note      text,
    closed_reason    text,
    closed_at        timestamptz,
    released_value   numeric(18, 2) NOT NULL DEFAULT 0,      -- what closing gave back to the budget
    retention_released_at timestamptz,
    retention_bill_id uuid,
    created_by       text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    submitted_by     text,
    submitted_at     timestamptz,
    approved_at      timestamptz,
    UNIQUE (tenant_id, number),
    FOREIGN KEY (tenant_id, project_code) REFERENCES projects (tenant_id, code)
);
CREATE INDEX work_orders_project_idx ON work_orders (tenant_id, project_code);

CREATE FUNCTION work_order_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'work orders are kept for the record';
    END IF;
    IF OLD.status IN ('approved', 'closed') AND (NEW.lines <> OLD.lines OR NEW.vendor_id <> OLD.vendor_id OR NEW.taxable <> OLD.taxable
        OR NEW.gst_rate <> OLD.gst_rate OR NEW.retention_pct <> OLD.retention_pct OR NEW.project_code <> OLD.project_code) THEN
        RAISE EXCEPTION 'an approved work order keeps its lines, rates, vendor and retention';
    END IF;
    IF OLD.status = 'cancelled' OR (OLD.status = 'closed' AND NEW.status <> 'closed') THEN
        RAISE EXCEPTION 'a cancelled or closed work order cannot change status';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER work_orders_guard BEFORE UPDATE OR DELETE ON work_orders FOR EACH ROW EXECUTE FUNCTION work_order_guard();

CREATE TABLE work_measurements (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      uuid NOT NULL REFERENCES tenants(id),
    number         text NOT NULL,
    work_order_id  uuid NOT NULL REFERENCES work_orders(id),
    measured_on    date NOT NULL,
    lines          jsonb NOT NULL,                        -- [{line_id, description, unit, qty, rate, value}]
    value          numeric(18, 2) NOT NULL CHECK (value > 0),
    note           text NOT NULL DEFAULT '',
    status         text NOT NULL DEFAULT 'recorded' CHECK (status IN ('recorded', 'certified', 'billed', 'rejected')),
    recorded_by    text NOT NULL,
    recorded_at    timestamptz NOT NULL DEFAULT now(),
    certified_by   text,
    certified_at   timestamptz,
    reject_note    text,
    bill_id        uuid,
    UNIQUE (tenant_id, number)
);
CREATE INDEX work_measurements_order_idx ON work_measurements (tenant_id, work_order_id);

CREATE FUNCTION work_measurement_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'measurements are kept for the record';
    END IF;
    IF NEW.lines <> OLD.lines OR NEW.value <> OLD.value OR NEW.work_order_id <> OLD.work_order_id THEN
        RAISE EXCEPTION 'a measurement is kept as it was recorded: reject it and record it again';
    END IF;
    IF OLD.status IN ('billed', 'rejected') THEN
        RAISE EXCEPTION 'a billed or rejected measurement cannot change';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER work_measurements_guard BEFORE UPDATE OR DELETE ON work_measurements FOR EACH ROW EXECUTE FUNCTION work_measurement_guard();

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['work_orders', 'work_measurements'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'', true)::uuid) '
            'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true)::uuid)', t);
    END LOOP;
END $$;
GRANT SELECT, INSERT, UPDATE ON work_orders, work_measurements TO enersynvra_app;

ALTER TABLE approval_steps DROP CONSTRAINT approval_steps_doc_type_check,
    ADD CONSTRAINT approval_steps_doc_type_check CHECK (doc_type IN ('quotation', 'purchase_order', 'change_order', 'work_order'));

-- Subcontract bills hold back retention; releasing it later makes it payable.
ALTER TABLE finance_documents DROP CONSTRAINT IF EXISTS finance_documents_bill_kind_check;
ALTER TABLE finance_documents ADD CONSTRAINT finance_documents_bill_kind_check CHECK (bill_kind IN ('goods', 'service', 'subcontract', 'retention'));
ALTER TABLE finance_documents ADD COLUMN retention numeric(18, 2) NOT NULL DEFAULT 0 CHECK (retention >= 0);
ALTER TABLE finance_documents ADD COLUMN work_order_id uuid REFERENCES work_orders(id);

DO $$
DECLARE t record; c record;
BEGIN
    FOR t IN SELECT id FROM tenants LOOP
        PERFORM set_config('app.tenant_id', t.id::text, true);
        FOR c IN SELECT code FROM companies WHERE tenant_id = t.id LOOP
            INSERT INTO accounts (tenant_id, company, code, name, type, account_group) VALUES
                (t.id, c.code, '210300', 'Retention payable to subcontractors', 'liability', 'Payables')
            ON CONFLICT DO NOTHING;
        END LOOP;
    END LOOP;
    PERFORM set_config('app.tenant_id', '', true);
END $$;
