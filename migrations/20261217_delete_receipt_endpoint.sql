-- Registers DELETE /trx/{trx_id} (hard delete of an unreconciled receipt).
-- PermissionMiddleware matches by path, not method; no other route lives on this path.
-- Reuses the permission of manual reconciliation so the same roles reach both.
INSERT INTO endpoints (path, perm_id)
SELECT '/trx/{trx_id}', perm_id
FROM endpoints
WHERE path = '/trx/{trx_id}/reconcile'
  AND NOT EXISTS (SELECT 1 FROM endpoints WHERE path = '/trx/{trx_id}');
