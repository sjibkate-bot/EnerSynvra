-- Stock control: material requests from site, consumption at site, physical stock counts with variance,
-- and the new stock movements they make.

-- Stock movements gain two kinds: material used at site, and the correction a physical count makes.
ALTER TABLE stock_moves DROP CONSTRAINT IF EXISTS stock_moves_kind_check;
ALTER TABLE stock_moves ADD CONSTRAINT stock_moves_kind_check
    CHECK (kind IN ('receipt', 'issue_out', 'issue_in', 'consumed', 'count_adjust'));
ALTER TABLE stock_moves DROP CONSTRAINT IF EXISTS stock_moves_ref_type_check;
ALTER TABLE stock_moves ADD CONSTRAINT stock_moves_ref_type_check
    CHECK (ref_type IN ('goods_receipt', 'issue', 'consumption', 'count'));

-- A site asks the store for material; the Purchase head (or the CEO when no one holds that duty) approves;
-- the store issues against it, in one go or in parts.
CREATE TABLE store_requests (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      uuid NOT NULL REFERENCES tenants(id),
    number         text NOT NULL,
    project_code   text NOT NULL,
    needed_by      date,
    lines          jsonb NOT NULL,    -- [{item_code, name, category, unit, qty, issued}]
    reason         text NOT NULL DEFAULT '',
    status         text NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'withdrawn', 'part_issued', 'issued', 'closed')),
    requested_by   text NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    decided_by     text,
    decided_as     text CHECK (decided_as IN ('holder', 'delegate')),
    decided_at     timestamptz,
    decision_note  text NOT NULL DEFAULT '',
    UNIQUE (tenant_id, number),
    FOREIGN KEY (tenant_id, project_code) REFERENCES projects (tenant_id, code)
);
CREATE INDEX store_requests_project_idx ON store_requests (tenant_id, project_code);

ALTER TABLE material_issues ADD COLUMN IF NOT EXISTS request_id uuid REFERENCES store_requests(id);

-- Material used at site, against the project and, optionally, a plan task.
CREATE TABLE site_consumptions (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants(id),
    number        text NOT NULL,
    project_code  text NOT NULL,
    used_on       date NOT NULL,
    task          text NOT NULL DEFAULT '',
    lines         jsonb NOT NULL,     -- [{item_code, name, category, unit, qty, rate, value}]
    value         numeric(18, 2) NOT NULL CHECK (value >= 0),
    note          text NOT NULL DEFAULT '',
    created_by    text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, number),
    FOREIGN KEY (tenant_id, project_code) REFERENCES projects (tenant_id, code)
);

-- A physical count of the store or of a site. The difference from the books becomes a stock movement;
-- at the store it is also posted to the books (stock against a variance account).
CREATE TABLE stock_counts (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id         uuid NOT NULL REFERENCES tenants(id),
    number            text NOT NULL,
    location          text NOT NULL,   -- 'STORE' or a project code (its site)
    counted_on        date NOT NULL,
    lines             jsonb NOT NULL,  -- [{item_code, name, category, unit, book, counted, difference, rate, value_difference, reason}]
    value_difference  numeric(18, 2) NOT NULL,
    note              text NOT NULL DEFAULT '',
    journal_id        text,
    created_by        text NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, number)
);
CREATE INDEX stock_counts_loc_idx ON stock_counts (tenant_id, location, counted_on);

CREATE TRIGGER site_consumptions_guard BEFORE UPDATE OR DELETE ON site_consumptions FOR EACH ROW EXECUTE FUNCTION supply_record_guard();
CREATE TRIGGER stock_counts_guard BEFORE UPDATE OR DELETE ON stock_counts FOR EACH ROW EXECUTE FUNCTION supply_record_guard();

CREATE FUNCTION store_request_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'store requests are kept for the record';
    END IF;
    IF NEW.project_code <> OLD.project_code OR NEW.requested_by <> OLD.requested_by OR NEW.number <> OLD.number THEN
        RAISE EXCEPTION 'a store request keeps its number, project and who raised it';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER store_requests_guard BEFORE UPDATE OR DELETE ON store_requests FOR EACH ROW EXECUTE FUNCTION store_request_guard();

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['store_requests', 'site_consumptions', 'stock_counts'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'', true)::uuid) '
                       'WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true)::uuid)', t);
    END LOOP;
END $$;
GRANT SELECT, INSERT, UPDATE ON store_requests TO enersynvra_app;
GRANT SELECT, INSERT ON site_consumptions, stock_counts TO enersynvra_app;
