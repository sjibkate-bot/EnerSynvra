-- Project documents with versions: drawings, agreements, statutory approvals, test reports, warranties, manuals and
-- handover papers, kept on the project. A new version replaces the one before it on screen; earlier versions are kept.

ALTER TABLE record_attachments ADD COLUMN title text;
ALTER TABLE record_attachments ADD COLUMN note text NOT NULL DEFAULT '';
ALTER TABLE record_attachments ADD COLUMN version integer NOT NULL DEFAULT 1 CHECK (version >= 1);
ALTER TABLE record_attachments ADD COLUMN replaces uuid REFERENCES record_attachments(id);
CREATE UNIQUE INDEX record_attachments_one_successor ON record_attachments (replaces) WHERE replaces IS NOT NULL AND deleted_at IS NULL;

ALTER TABLE record_attachments DROP CONSTRAINT IF EXISTS record_attachments_entity_type_check;
ALTER TABLE record_attachments ADD CONSTRAINT record_attachments_entity_type_check
    CHECK (entity_type IN ('lead', 'opportunity', 'survey', 'vendor', 'goods_receipt', 'change_order', 'project'));
ALTER TABLE record_comments DROP CONSTRAINT IF EXISTS record_comments_entity_type_check;
ALTER TABLE record_comments ADD CONSTRAINT record_comments_entity_type_check
    CHECK (entity_type IN ('lead', 'opportunity', 'survey', 'vendor', 'goods_receipt', 'change_order', 'project'));
ALTER TABLE record_attachments DROP CONSTRAINT IF EXISTS record_attachments_category_check;
ALTER TABLE record_attachments ADD CONSTRAINT record_attachments_category_check
    CHECK (category IN ('electricity_bill', 'site_photo', 'site_video', 'other',
                        'gst_certificate', 'pan_card', 'cancelled_cheque', 'msme_certificate', 'customer_approval',
                        'drawing', 'agreement', 'statutory_approval', 'test_report', 'warranty_certificate', 'om_manual',
                        'customer_kyc', 'handover'));
