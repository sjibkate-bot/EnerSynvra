-- Material moving back from a site: surplus returned to the store, or sent on to another project's site.
-- Both take the cost off the project it leaves; a transfer charges it to the project it reaches.

ALTER TABLE stock_moves DROP CONSTRAINT IF EXISTS stock_moves_kind_check;
ALTER TABLE stock_moves ADD CONSTRAINT stock_moves_kind_check
    CHECK (kind IN ('receipt', 'issue_out', 'issue_in', 'consumed', 'count_adjust', 'return_out', 'return_in', 'transfer_out', 'transfer_in'));
ALTER TABLE stock_moves DROP CONSTRAINT IF EXISTS stock_moves_ref_type_check;
ALTER TABLE stock_moves ADD CONSTRAINT stock_moves_ref_type_check
    CHECK (ref_type IN ('goods_receipt', 'issue', 'consumption', 'count', 'site_move'));

CREATE TABLE site_moves (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants(id),
    number        text NOT NULL,
    kind          text NOT NULL CHECK (kind IN ('return', 'transfer')),
    from_project  text NOT NULL,
    to_project    text,              -- set for a transfer; a return goes to the store
    moved_on      date NOT NULL,
    lines         jsonb NOT NULL,    -- [{item_code, name, category, unit, qty, rate, value, serials}]
    value         numeric(18, 2) NOT NULL,
    reason        text NOT NULL,
    journal_id    text,
    created_by    text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, number),
    FOREIGN KEY (tenant_id, from_project) REFERENCES projects (tenant_id, code),
    FOREIGN KEY (tenant_id, to_project) REFERENCES projects (tenant_id, code),
    CHECK ((kind = 'return') = (to_project IS NULL))
);
CREATE INDEX site_moves_from_idx ON site_moves (tenant_id, from_project);
CREATE INDEX site_moves_to_idx ON site_moves (tenant_id, to_project);
CREATE TRIGGER site_moves_guard BEFORE UPDATE OR DELETE ON site_moves FOR EACH ROW EXECUTE FUNCTION supply_record_guard();
ALTER TABLE site_moves ENABLE ROW LEVEL SECURITY;
ALTER TABLE site_moves FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON site_moves USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);
GRANT SELECT, INSERT ON site_moves TO enersynvra_app;
