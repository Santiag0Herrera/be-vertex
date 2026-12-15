-- Registers POST /auth/logout as a public route (perm_id NULL) so PermissionMiddleware
-- lets it through. Logout only clears the httpOnly auth cookie.
INSERT INTO endpoints (path, perm_id)
SELECT '/auth/logout', NULL
WHERE NOT EXISTS (SELECT 1 FROM endpoints WHERE path = '/auth/logout');
