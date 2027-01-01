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
