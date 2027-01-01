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
