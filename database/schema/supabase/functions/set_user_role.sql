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
