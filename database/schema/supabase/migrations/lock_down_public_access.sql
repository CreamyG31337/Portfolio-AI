-- Migration: lock_down_public_access
-- Applied to prod: 2026-12-31
-- Purpose: Limit table, view and function access to the roles that need it.
-- Signed-in and service-role reads are unchanged.
-- "Users can view contributions for accessible contributors" joins auth.users, so
-- it must not be evaluated for anon (it would raise instead of returning no rows).

ALTER POLICY "Allow service role operations" ON public.fund_contributions TO authenticated, service_role;
ALTER POLICY "Users can view contributions for accessible contributors" ON public.fund_contributions TO authenticated;
ALTER POLICY "Allow all operations on dividend_log" ON public.dividend_log TO authenticated, service_role;
ALTER POLICY "Allow all operations on fund_thesis" ON public.fund_thesis TO authenticated, service_role;
ALTER POLICY "Allow all operations on fund_thesis_pillars" ON public.fund_thesis_pillars TO authenticated, service_role;

REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.dividend_log, public.fund_thesis, public.fund_thesis_pillars, public.user_funds FROM anon, authenticated;
REVOKE INSERT, DELETE, TRUNCATE ON public.fund_contributions FROM anon, authenticated;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.user_profiles FROM anon, authenticated;
GRANT UPDATE (full_name, email, preferences, updated_at) ON public.user_profiles TO authenticated;

REVOKE ALL ON public.contributor_ownership, public.fund_contributor_summary, public.fund_thesis_with_pillars FROM anon;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.contributor_ownership, public.fund_contributor_summary, public.fund_thesis_with_pillars, public.latest_positions, public.congress_trades_enriched FROM anon, authenticated;

REVOKE EXECUTE ON FUNCTION public.assign_fund_to_user(text, text), public.remove_fund_from_user(text, text), public.list_users_with_funds() FROM PUBLIC, anon, authenticated;
REVOKE EXECUTE ON FUNCTION public.list_unregistered_contributors(), public.grant_contributor_access(text, text, text), public.revoke_contributor_access(text, text) FROM PUBLIC, anon;
