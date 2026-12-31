-- Migration: revoke_public_execute_on_admin_rpcs
-- Applied to prod: 2026-12-31
-- Purpose: Limit admin functions to the service role, which is what the dashboard uses.
--
-- Run again after re-creating any of these functions from functions/*.sql:
-- DROP + CREATE restores the default grants.
--
-- Rollback:
--   GRANT EXECUTE ON FUNCTION <signature> TO PUBLIC, anon, authenticated;

REVOKE EXECUTE ON FUNCTION
    public.set_user_role(text, text),
    public.delete_user_safe(text),
    public.grant_admin_role(text),
    public.revoke_admin_role(text)
FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION
    public.set_user_role(text, text),
    public.delete_user_safe(text),
    public.grant_admin_role(text),
    public.revoke_admin_role(text)
TO service_role;
