-- Migration: tighten_remaining_access
-- Purpose: Limit remaining tables, views and functions to the roles that use them.
-- Apply after the dashboard version that does by-id lookups with the service key.

-- 1. Server-only functions
REVOKE EXECUTE ON FUNCTION
    public.enqueue_ai_task(text, text, jsonb, integer, text, integer),
    public.lease_ai_task(text, text, text[], integer),
    public.heartbeat_ai_task(uuid, text, integer),
    public.complete_ai_task(uuid, text),
    public.fail_ai_task(uuid, text, text, text),
    public.release_ai_task(uuid, text, text, text, boolean, integer),
    public.backfill_preconverted_values(character varying),
    public.calculate_daily_performance(date, character varying),
    public.create_user_profile(),
    public.get_user_funds(uuid),
    public.user_has_fund_access(uuid, character varying),
    public.can_modify_data(uuid)
FROM PUBLIC, anon, authenticated;

-- Used by RLS policies, so signed-in users keep it, but only for themselves.
REVOKE EXECUTE ON FUNCTION public.is_admin(uuid) FROM PUBLIC, anon;
REVOKE EXECUTE ON FUNCTION public.user_has_contributor_access(uuid, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.is_admin(uuid), public.user_has_contributor_access(uuid, text) TO authenticated, service_role;
ALTER POLICY "Users can view assigned funds" ON public.funds TO authenticated;

CREATE OR REPLACE FUNCTION public.is_admin(user_uuid uuid)
 RETURNS boolean
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
BEGIN
    RETURN (auth.uid() IS NULL OR auth.uid() = user_uuid) AND EXISTS (
        SELECT 1 FROM user_profiles
        WHERE user_id = user_uuid AND role IN ('admin', 'readonly_admin')
    );
END;
$function$;

-- 2. Preferences: your own, or any user's when the dashboard asks with the service key.
-- Admins may read another user's (used while viewing the site as that user).
CREATE OR REPLACE FUNCTION public.get_user_preference(pref_key text, user_uuid uuid DEFAULT NULL::uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
DECLARE
    target_user_uuid UUID := COALESCE(user_uuid, auth.uid());
    pref_value JSONB;
BEGIN
    IF target_user_uuid IS NULL THEN
        RETURN NULL;
    END IF;

    IF COALESCE(auth.role(), '') <> 'service_role'
       AND target_user_uuid IS DISTINCT FROM auth.uid()
       AND NOT (auth.uid() IS NOT NULL AND is_admin(auth.uid())) THEN
        RAISE EXCEPTION 'Not allowed to read this preference' USING ERRCODE = '42501';
    END IF;

    SELECT preferences->pref_key INTO pref_value
    FROM user_profiles
    WHERE user_id = target_user_uuid;

    RETURN pref_value;
END;
$function$;

CREATE OR REPLACE FUNCTION public.set_user_preference(pref_key text, pref_value text, user_uuid uuid DEFAULT NULL::uuid)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
DECLARE
    target_user_uuid UUID := COALESCE(user_uuid, auth.uid());
    rows_updated INTEGER;
    pref_value_jsonb JSONB;
BEGIN
    IF target_user_uuid IS NULL THEN
        RAISE WARNING 'set_user_preference: no user';
        RETURN FALSE;
    END IF;

    IF COALESCE(auth.role(), '') <> 'service_role' AND target_user_uuid IS DISTINCT FROM auth.uid() THEN
        RAISE EXCEPTION 'Not allowed to change this preference' USING ERRCODE = '42501';
    END IF;

    BEGIN
        pref_value_jsonb := pref_value::jsonb;
    EXCEPTION WHEN OTHERS THEN
        pref_value_jsonb := to_jsonb(pref_value);
    END;

    UPDATE user_profiles
    SET preferences = jsonb_set(COALESCE(preferences, '{}'::jsonb), ARRAY[pref_key], pref_value_jsonb, true),
        updated_at = NOW()
    WHERE user_id = target_user_uuid;

    GET DIAGNOSTICS rows_updated = ROW_COUNT;
    IF rows_updated = 0 THEN
        RAISE WARNING 'set_user_preference: no profile for user_id %', target_user_uuid;
    END IF;
    RETURN rows_updated > 0;
END;
$function$;

-- 3. Ticker lists: per-fund tables only for the service key
CREATE OR REPLACE FUNCTION public.get_distinct_column_values(p_table text, p_column text)
 RETURNS TABLE(value text)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
BEGIN
    IF p_table NOT IN (
        'securities', 'watched_tickers', 'congress_trades', 'congress_trades_enriched', 'insider_trades'
    ) AND NOT (p_table IN ('portfolio_positions', 'trade_log') AND COALESCE(auth.role(), '') = 'service_role') THEN
        RAISE EXCEPTION 'Table "%" is not in the allowed whitelist', p_table;
    END IF;

    IF p_column !~ '^[a-zA-Z_][a-zA-Z0-9_]*$' THEN
        RAISE EXCEPTION 'Invalid column name: %', p_column;
    END IF;

    RETURN QUERY EXECUTE format(
        'SELECT DISTINCT %I::TEXT AS value FROM %I WHERE %I IS NOT NULL ORDER BY 1',
        p_column, p_table, p_column
    );
END;
$function$;

-- 4. Market data is written by the server only
DROP POLICY IF EXISTS "Allow service role to insert benchmark data" ON public.benchmark_data;
DROP POLICY IF EXISTS "Allow service role to update benchmark data" ON public.benchmark_data;
DROP POLICY IF EXISTS "Allow authenticated users to manage exchange_rates" ON public.exchange_rates;
REVOKE INSERT, UPDATE, DELETE ON public.benchmark_data, public.exchange_rates FROM authenticated;

-- 5. Dividends and fund theses follow fund access, like trade_log
DROP POLICY IF EXISTS "Allow all operations on dividend_log" ON public.dividend_log;
CREATE POLICY "Users can view dividends for their funds" ON public.dividend_log
    FOR SELECT TO authenticated USING (
        fund IN (SELECT uf.fund_name FROM public.user_funds uf WHERE uf.user_id = (SELECT auth.uid()))
        OR fund IN (SELECT fc.fund FROM public.fund_contributions fc
                    WHERE normalize_email(fc.email::text) = normalize_email((SELECT up.email FROM public.user_profiles up WHERE up.user_id = (SELECT auth.uid()))::text))
        OR EXISTS (SELECT 1 FROM public.user_profiles up WHERE up.user_id = (SELECT auth.uid()) AND up.role::text = 'admin')
    );
CREATE POLICY "Allow service role full access" ON public.dividend_log
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS "Allow all operations on fund_thesis" ON public.fund_thesis;
CREATE POLICY "Users can view theses for their funds" ON public.fund_thesis
    FOR SELECT TO authenticated USING (
        fund IN (SELECT uf.fund_name FROM public.user_funds uf WHERE uf.user_id = (SELECT auth.uid()))
        OR fund IN (SELECT fc.fund FROM public.fund_contributions fc
                    WHERE normalize_email(fc.email::text) = normalize_email((SELECT up.email FROM public.user_profiles up WHERE up.user_id = (SELECT auth.uid()))::text))
        OR EXISTS (SELECT 1 FROM public.user_profiles up WHERE up.user_id = (SELECT auth.uid()) AND up.role::text = 'admin')
    );
CREATE POLICY "Allow service role full access" ON public.fund_thesis
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS "Allow all operations on fund_thesis_pillars" ON public.fund_thesis_pillars;
CREATE POLICY "Users can view pillars for visible theses" ON public.fund_thesis_pillars
    FOR SELECT TO authenticated USING (thesis_id IN (SELECT ft.id FROM public.fund_thesis ft));
CREATE POLICY "Allow service role full access" ON public.fund_thesis_pillars
    FOR ALL TO service_role USING (true) WITH CHECK (true);

-- 6. Views run with the caller's permissions
CREATE POLICY "Allow authenticated users to read congress trade returns" ON public.congress_trade_returns
    FOR SELECT TO authenticated USING (true);
ALTER VIEW public.congress_trades_enriched SET (security_invoker = true);
ALTER VIEW public.fund_thesis_with_pillars SET (security_invoker = true);

-- 7. Operational tables: admins only
ALTER POLICY "Allow authenticated users to read ai task queue" ON public.ai_task_queue USING ((SELECT is_admin(auth.uid())));
ALTER POLICY "Allow authenticated users to read job executions" ON public.job_executions USING ((SELECT is_admin(auth.uid())));
ALTER POLICY "Anyone can view system settings" ON public.system_settings USING ((SELECT is_admin(auth.uid())));

-- 8. Contributor access changes go through the admin functions
DROP POLICY IF EXISTS "Owners can grant access to their contributors" ON public.contributor_access;

-- 9. Leftover grants, RLS on retired tables, fixed search_path
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA public FROM anon;
REVOKE TRUNCATE, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA public FROM authenticated;
ALTER TABLE IF EXISTS public._deprecated_ui_ai_rollup_fund_20260520 ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public._deprecated_ui_ai_summary_20260520 ENABLE ROW LEVEL SECURITY;

ALTER FUNCTION public.assign_fund_to_user(text, text) SET search_path TO 'public';
ALTER FUNCTION public.can_modify_data(uuid) SET search_path TO 'public';
ALTER FUNCTION public.congress_trades_preserve_quality() SET search_path TO 'public';
ALTER FUNCTION public.get_politician_leaderboard(date, integer) SET search_path TO 'public';
ALTER FUNCTION public.get_user_preferences() SET search_path TO 'public';
ALTER FUNCTION public.grant_admin_role(text) SET search_path TO 'public';
ALTER FUNCTION public.list_users_with_funds() SET search_path TO 'public';
ALTER FUNCTION public.revoke_admin_role(text) SET search_path TO 'public';
ALTER FUNCTION public.set_portfolio_position_date_only() SET search_path TO 'public';
ALTER FUNCTION public.set_user_role(text, text) SET search_path TO 'public';
ALTER FUNCTION public.user_has_contributor_access(uuid, text) SET search_path TO 'public';

-- 10. New tables and functions start private. Grant access explicitly, with RLS policies.
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON TABLES FROM anon, authenticated;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE EXECUTE ON FUNCTIONS FROM anon, authenticated;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
