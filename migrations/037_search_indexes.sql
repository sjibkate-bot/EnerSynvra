-- Fast "contains" search on the names people type into search boxes, so search stays quick
-- when a company has thousands of leads, customers, vendors and items.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX IF NOT EXISTS leads_company_trgm ON leads USING gin (company_name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS leads_contact_trgm ON leads USING gin (contact_name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS parties_name_trgm ON parties USING gin (name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS opportunities_title_trgm ON opportunities USING gin (title gin_trgm_ops);
CREATE INDEX IF NOT EXISTS projects_name_trgm ON projects USING gin (name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS vendors_name_trgm ON vendors USING gin (name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS items_name_trgm ON items USING gin (name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS work_orders_title_trgm ON work_orders USING gin (title gin_trgm_ops);
