-- Ensures DELETE /trx/{trx_id} is registered in endpoints.
-- 20261217_delete_receipt_endpoint.sql copied the permission of
-- /trx/{trx_id}/reconcile and inserted nothing when that row was missing.
-- Falls back to the admin permission, the role allowed to delete receipts.
-- Idempotent: does nothing if the row already exists.
INSERT INTO endpoints (path, perm_id)
SELECT
    '/trx/{trx_id}',
    COALESCE(
        (SELECT perm_id FROM endpoints WHERE path = '/trx/{trx_id}/reconcile'),
        (SELECT id FROM permissions WHERE level = 'admin' ORDER BY id LIMIT 1)
    )
WHERE NOT EXISTS (SELECT 1 FROM endpoints WHERE path = '/trx/{trx_id}');
