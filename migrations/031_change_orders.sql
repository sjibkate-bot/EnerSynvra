-- Change orders on a won project.
--
-- Two kinds:
--   customer  - the customer asks for more or less. The contract value, billing milestones, budget, materials list and
--               target date can all change. The customer's signed copy is attached before it goes for approval.
--   materials - an internal bill of materials revision (for example after engineering revises the design). Only the
--               materials list and the budget change.
-- Each runs through the approval chain; nothing changes on the project until the last approval.

CREATE TABLE change_orders (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid NOT NULL REFERENCES tenants(id),
    number           text NOT NULL,
    project_code     text NOT NULL,
    kind             text NOT NULL CHECK (kind IN ('customer', 'materials')),
    title            text NOT NULL CHECK (length(trim(title)) >= 5),
    reason           text NOT NULL DEFAULT '',
    status           text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'pending_approval', 'approved', 'cancelled')),
    lines            jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{action, material_id, item_code, name, category, unit, qty_from, qty_to, budget_rate, value}]
    materials_change numeric(18, 2) NOT NULL DEFAULT 0,
    other_cost       numeric(18, 2) NOT NULL DEFAULT 0,    -- labour, services and anything not on the materials list
    other_cost_note  text NOT NULL DEFAULT '',
    cost_change      numeric(18, 2) NOT NULL DEFAULT 0,    -- materials_change + other_cost
    contract_change  numeric(18, 2) NOT NULL DEFAULT 0,
    billing          text CHECK (billing IN ('own', 'spread')),
    new_target       date,
    customer_ref     text NOT NULL DEFAULT '',
    design_id        uuid REFERENCES designs(id),
    applied          jsonb,                                 -- what the approval changed, for the record
    return_note      text,
    created_by       text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    submitted_by     text,
    submitted_at     timestamptz,
    approved_at      timestamptz,
    UNIQUE (tenant_id, number),
    FOREIGN KEY (tenant_id, project_code) REFERENCES projects (tenant_id, code),
    CHECK (kind = 'customer' OR (contract_change = 0 AND billing IS NULL AND new_target IS NULL)),
    CHECK (cost_change = materials_change + other_cost)
);
CREATE INDEX change_orders_project_idx ON change_orders (tenant_id, project_code, created_at);

CREATE FUNCTION change_order_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'change orders are kept for the record';
    END IF;
    IF OLD.status IN ('approved', 'cancelled') THEN
        RAISE EXCEPTION 'an approved or cancelled change order cannot be changed';
    END IF;
    IF NEW.project_code <> OLD.project_code OR NEW.kind <> OLD.kind OR NEW.number <> OLD.number THEN
        RAISE EXCEPTION 'a change order keeps its project, kind and number';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER change_orders_guard BEFORE UPDATE OR DELETE ON change_orders FOR EACH ROW EXECUTE FUNCTION change_order_guard();

ALTER TABLE change_orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE change_orders FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON change_orders USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid);
GRANT SELECT, INSERT, UPDATE ON change_orders TO enersynvra_app;

-- The materials list: an approved change order can change a line's quantity (never below what is ordered) or add lines.
-- Everything else about a line stays as it was; the change order holds the before and after.
ALTER TABLE project_materials DROP CONSTRAINT IF EXISTS project_materials_qty_check;
ALTER TABLE project_materials ADD CONSTRAINT project_materials_qty_check CHECK (qty >= 0);
ALTER TABLE project_materials DROP CONSTRAINT IF EXISTS project_materials_source_check;
ALTER TABLE project_materials ADD CONSTRAINT project_materials_source_check CHECK (source IN ('bom', 'request', 'order', 'change'));
ALTER TABLE project_materials ADD COLUMN change_order_id uuid REFERENCES change_orders(id);
ALTER TABLE project_materials ADD COLUMN revised_by uuid REFERENCES change_orders(id);
ALTER TABLE project_materials ADD CONSTRAINT project_materials_change_check CHECK ((source = 'change') = (change_order_id IS NOT NULL));

CREATE OR REPLACE FUNCTION project_material_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'materials lines are kept as they are: raise a request or a change order';
    END IF;
    IF NEW.revised_by IS NULL OR NEW.revised_by IS NOT DISTINCT FROM OLD.revised_by
       OR (to_jsonb(NEW) - 'qty' - 'revised_by') <> (to_jsonb(OLD) - 'qty' - 'revised_by') THEN
        RAISE EXCEPTION 'materials lines change only by an approved change order, and only in quantity';
    END IF;
    RETURN NEW;
END $$;
GRANT UPDATE (qty, revised_by) ON project_materials TO enersynvra_app;

ALTER TABLE approval_steps DROP CONSTRAINT approval_steps_doc_type_check,
    ADD CONSTRAINT approval_steps_doc_type_check CHECK (doc_type IN ('quotation', 'purchase_order', 'change_order'));

ALTER TABLE record_attachments DROP CONSTRAINT IF EXISTS record_attachments_entity_type_check;
ALTER TABLE record_attachments ADD CONSTRAINT record_attachments_entity_type_check
    CHECK (entity_type IN ('lead', 'opportunity', 'survey', 'vendor', 'goods_receipt', 'change_order'));
ALTER TABLE record_comments DROP CONSTRAINT IF EXISTS record_comments_entity_type_check;
ALTER TABLE record_comments ADD CONSTRAINT record_comments_entity_type_check
    CHECK (entity_type IN ('lead', 'opportunity', 'survey', 'vendor', 'goods_receipt', 'change_order'));
ALTER TABLE record_attachments DROP CONSTRAINT IF EXISTS record_attachments_category_check;
ALTER TABLE record_attachments ADD CONSTRAINT record_attachments_category_check
    CHECK (category IN ('electricity_bill', 'site_photo', 'site_video', 'other',
                        'gst_certificate', 'pan_card', 'cancelled_cheque', 'msme_certificate', 'customer_approval'));
