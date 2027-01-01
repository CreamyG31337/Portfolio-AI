-- Migration: admin_fund_and_role_functions
-- Purpose: All-or-nothing fund rename/delete/wipe, and a working last-admin check.
-- Apply before the dashboard version that calls these functions. Server-only.

-- Renaming a fund updates its watchlist, like every other table that references funds(name).
ALTER TABLE public.watched_tickers_v2 DROP CONSTRAINT fk_watched_tickers_v2_fund;
ALTER TABLE public.watched_tickers_v2 ADD CONSTRAINT fk_watched_tickers_v2_fund
    FOREIGN KEY (fund) REFERENCES public.funds(name) ON UPDATE CASCADE;

CREATE OR REPLACE FUNCTION public.rename_fund(p_old text, p_new text)
 RETURNS json
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
BEGIN
    PERFORM 1 FROM funds WHERE name = p_old FOR UPDATE;
    IF NOT FOUND THEN
        RETURN json_build_object('success', false, 'not_found', true, 'message', format('Fund ''%s'' not found', p_old));
    END IF;
    IF EXISTS (SELECT 1 FROM funds WHERE name = p_new) THEN
        RETURN json_build_object('success', false, 'message', format('Fund ''%s'' already exists', p_new));
    END IF;

    -- Tables with a foreign key to funds(name) follow through ON UPDATE CASCADE.
    UPDATE funds SET name = p_new WHERE name = p_old;
    UPDATE cash_balances SET fund = p_new WHERE fund = p_old;
    UPDATE user_funds SET fund_name = p_new WHERE fund_name = p_old;
    UPDATE corporate_actions SET fund = p_new WHERE fund = p_old;
    UPDATE ai_conversations SET fund = p_new WHERE fund = p_old;
    UPDATE ai_assistant_chats SET fund = p_new WHERE fund = p_old;
    UPDATE job_executions SET fund_name = p_new WHERE fund_name = p_old;
    UPDATE user_profiles SET preferences = jsonb_set(preferences, '{selected_fund}', to_jsonb(p_new))
    WHERE preferences->>'selected_fund' = p_old;

    RETURN json_build_object('success', true, 'message', format('Fund renamed from ''%s'' to ''%s''', p_old, p_new));
END;
$function$;

-- Deletes a fund and its records. Production funds must be switched to test first.
CREATE OR REPLACE FUNCTION public.delete_fund(p_fund text)
 RETURNS json
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
DECLARE
    v_id integer;
    v_production boolean;
BEGIN
    SELECT id, COALESCE(is_production, false) INTO v_id, v_production FROM funds WHERE name = p_fund FOR UPDATE;
    IF NOT FOUND THEN
        RETURN json_build_object('success', false, 'not_found', true, 'message', format('Fund ''%s'' not found', p_fund));
    END IF;
    IF v_production THEN
        RETURN json_build_object('success', false, 'message', format('''%s'' is a production fund. Turn off production before deleting it.', p_fund));
    END IF;

    DELETE FROM dividend_log WHERE fund = p_fund;  -- before trade_log, which it references
    DELETE FROM trade_log WHERE fund = p_fund;
    DELETE FROM portfolio_positions WHERE fund = p_fund;
    DELETE FROM performance_metrics WHERE fund = p_fund;
    DELETE FROM cash_balances WHERE fund = p_fund;
    DELETE FROM fund_contributions WHERE fund = p_fund OR fund_id = v_id;
    DELETE FROM fund_thesis WHERE fund = p_fund;
    DELETE FROM watched_tickers_v2 WHERE fund = p_fund;
    DELETE FROM corporate_actions WHERE fund = p_fund;
    DELETE FROM user_funds WHERE fund_name = p_fund OR fund_id = v_id;
    UPDATE user_profiles SET preferences = preferences - 'selected_fund' WHERE preferences->>'selected_fund' = p_fund;
    DELETE FROM funds WHERE id = v_id;

    RETURN json_build_object('success', true, 'message', format('Fund ''%s'' deleted successfully', p_fund));
END;
$function$;

CREATE OR REPLACE FUNCTION public.wipe_fund(p_fund text, p_wipe_trades boolean DEFAULT false, p_force boolean DEFAULT false)
 RETURNS json
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
DECLARE
    v_production boolean;
BEGIN
    SELECT COALESCE(is_production, false) INTO v_production FROM funds WHERE name = p_fund FOR UPDATE;
    IF NOT FOUND THEN
        RETURN json_build_object('success', false, 'not_found', true, 'message', format('Fund ''%s'' not found', p_fund));
    END IF;
    IF v_production AND NOT COALESCE(p_force, false) THEN
        RETURN json_build_object('success', false, 'message', format('''%s'' is a production fund. Wiping it needs the force flag.', p_fund));
    END IF;

    DELETE FROM portfolio_positions WHERE fund = p_fund;
    IF p_wipe_trades THEN
        UPDATE dividend_log SET trade_log_id = NULL
        WHERE trade_log_id IN (SELECT id FROM trade_log WHERE fund = p_fund);
        DELETE FROM trade_log WHERE fund = p_fund;
    END IF;
    UPDATE cash_balances SET amount = 0, updated_at = NOW() WHERE fund = p_fund;

    RETURN json_build_object('success', true, 'message', format('Data wiped for ''%s''', p_fund));
END;
$function$;

-- v_role, because a variable named current_role is read as the SQL keyword.
CREATE OR REPLACE FUNCTION public.set_user_role(user_email text, new_role text)
 RETURNS json
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
DECLARE
    v_user_id UUID;
    v_role TEXT;
BEGIN
    -- Who may call this, and the "not your own role" rule, are checked by the dashboard.
    IF new_role IS NULL OR new_role NOT IN ('user', 'readonly_admin', 'admin') THEN
        RETURN json_build_object('success', false, 'message', format('Invalid role: %s. Must be user, readonly_admin, or admin', new_role));
    END IF;

    -- Lock the admins so two demotions at once cannot remove the last one.
    PERFORM 1 FROM user_profiles WHERE role = 'admin' ORDER BY user_id FOR UPDATE;

    SELECT up.user_id, up.role INTO v_user_id, v_role
    FROM user_profiles up
    INNER JOIN auth.users au ON up.user_id = au.id
    WHERE lower(au.email) = lower(user_email);

    IF v_user_id IS NULL THEN
        RETURN json_build_object('success', false, 'message', format('User with email %s not found', user_email));
    END IF;
    IF v_role = new_role THEN
        RETURN json_build_object('success', false, 'message', format('%s already has role: %s', user_email, new_role));
    END IF;
    IF v_role = 'admin' AND (SELECT COUNT(*) FROM user_profiles WHERE role = 'admin') <= 1 THEN
        RETURN json_build_object('success', false, 'message', 'Cannot demote the last admin. At least one admin must exist.');
    END IF;

    UPDATE user_profiles SET role = new_role, updated_at = NOW() WHERE user_id = v_user_id;

    RETURN json_build_object('success', true, 'message', format('Successfully set %s role to %s', user_email, new_role));
END;
$function$;

-- Kept for existing callers; set_user_role holds the rules.
CREATE OR REPLACE FUNCTION public.grant_admin_role(user_email text)
 RETURNS json LANGUAGE sql SECURITY DEFINER SET search_path TO 'public'
AS $function$ SELECT set_user_role(user_email, 'admin'); $function$;

CREATE OR REPLACE FUNCTION public.revoke_admin_role(user_email text)
 RETURNS json LANGUAGE sql SECURITY DEFINER SET search_path TO 'public'
AS $function$ SELECT set_user_role(user_email, 'user'); $function$;

-- Writes go through the server, so these signed-in write policies are unused.
DROP POLICY IF EXISTS "Users can insert their own fund assignments" ON public.user_funds;
DROP POLICY IF EXISTS "Users can update their own fund assignments" ON public.user_funds;
DROP POLICY IF EXISTS "Users can delete their own fund assignments" ON public.user_funds;
DROP POLICY IF EXISTS "Users can insert contributions for accessible contributors" ON public.fund_contributions;
DROP POLICY IF EXISTS "Users can update contributions for accessible contributors" ON public.fund_contributions;
DROP POLICY IF EXISTS "Users can insert their own profile" ON public.user_profiles;

REVOKE EXECUTE ON FUNCTION
    public.rename_fund(text, text), public.delete_fund(text), public.wipe_fund(text, boolean, boolean),
    public.set_user_role(text, text), public.grant_admin_role(text), public.revoke_admin_role(text)
FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION
    public.rename_fund(text, text), public.delete_fund(text), public.wipe_fund(text, boolean, boolean),
    public.set_user_role(text, text), public.grant_admin_role(text), public.revoke_admin_role(text)
TO service_role;
