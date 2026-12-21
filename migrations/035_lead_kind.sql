-- What an enquiry is for, from the first contact: solar, water treatment or control panels.
ALTER TABLE leads ADD COLUMN kind text NOT NULL DEFAULT 'solar' CHECK (kind IN ('solar', 'water', 'panels'));
ALTER TABLE leads ADD COLUMN capacity_kld numeric(10, 2) CHECK (capacity_kld IS NULL OR capacity_kld > 0);
ALTER TABLE leads ADD COLUMN panel_count integer CHECK (panel_count IS NULL OR panel_count > 0);
