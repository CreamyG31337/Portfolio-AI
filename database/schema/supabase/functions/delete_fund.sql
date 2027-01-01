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
