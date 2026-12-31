-- Migration: restrict_contributor_data
-- Purpose: Signed-in users see only their own contributions, plus contributors
-- they were given access to. Admins see everything. Contributor access can only
-- be changed by admins. Also fixes format() specifiers that made
-- grant_contributor_access and revoke_contributor_access raise.

-- 1. fund_contributions
ALTER POLICY "Allow service role operations" ON public.fund_contributions TO service_role;

-- Previously joined auth.users, which the authenticated role cannot read.
-- Matching on the user's own email is covered by the policy below.
ALTER POLICY "Users can view contributions for accessible contributors" ON public.fund_contributions
    USING (contributor_id IN (
        SELECT ca.contributor_id FROM public.contributor_access ca WHERE ca.user_id = auth.uid()
    ));

-- Previously also matched every contribution in any fund assigned to the user.
ALTER POLICY "Users can view contributions for their funds" ON public.fund_contributions
    USING (normalize_email(email::text) = normalize_email((
        SELECT up.email FROM public.user_profiles up WHERE up.user_id = auth.uid()
    )::text));

-- 2. Views that bypass RLS. The dashboard needs only the contributor count.
REVOKE ALL ON public.contributor_ownership FROM authenticated;
REVOKE ALL ON public.fund_contributor_summary FROM authenticated;
GRANT SELECT (fund, total_contributors) ON public.fund_contributor_summary TO authenticated;

-- 3. Functions
CREATE OR REPLACE FUNCTION public.grant_contributor_access(contributor_email text, user_email text, access_level text DEFAULT 'viewer'::text)
 RETURNS json
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
DECLARE
    target_contributor_id UUID;
    target_user_id UUID;
BEGIN
    IF COALESCE(auth.role(), '') <> 'service_role' AND NOT can_modify_data(auth.uid()) THEN
        RETURN json_build_object('success', false, 'message', 'Permission denied: only admins can change contributor access');
    END IF;

    SELECT id INTO target_contributor_id
    FROM contributors
    WHERE normalize_email(email) = normalize_email(contributor_email);

    IF target_contributor_id IS NULL THEN
        RETURN json_build_object('success', false, 'message', format('Contributor with email %s not found', contributor_email));
    END IF;

    SELECT id INTO target_user_id
    FROM auth.users
    WHERE normalize_email(email) = normalize_email(user_email);

    IF target_user_id IS NULL THEN
        RETURN json_build_object('success', false, 'message', format('User with email %s not found', user_email));
    END IF;

    INSERT INTO contributor_access (contributor_id, user_id, access_level, granted_by)
    VALUES (target_contributor_id, target_user_id, access_level, auth.uid())
    ON CONFLICT (contributor_id, user_id)
    DO UPDATE SET
        access_level = EXCLUDED.access_level,
        granted_by = EXCLUDED.granted_by,
        granted_at = NOW();

    RETURN json_build_object('success', true, 'message', format('Access granted: %s can view %s', user_email, contributor_email));
END;
$function$;

CREATE OR REPLACE FUNCTION public.revoke_contributor_access(contributor_email text, user_email text)
 RETURNS json
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
DECLARE
    target_contributor_id UUID;
    target_user_id UUID;
    rows_deleted INTEGER;
BEGIN
    IF COALESCE(auth.role(), '') <> 'service_role' AND NOT can_modify_data(auth.uid()) THEN
        RETURN json_build_object('success', false, 'message', 'Permission denied: only admins can change contributor access');
    END IF;

    SELECT id INTO target_contributor_id FROM contributors
    WHERE normalize_email(email) = normalize_email(contributor_email);

    SELECT id INTO target_user_id FROM auth.users
    WHERE normalize_email(email) = normalize_email(user_email);

    IF target_contributor_id IS NULL OR target_user_id IS NULL THEN
        RETURN json_build_object('success', false, 'message', 'Contributor or user not found');
    END IF;

    DELETE FROM contributor_access
    WHERE contributor_id = target_contributor_id
      AND user_id = target_user_id;

    GET DIAGNOSTICS rows_deleted = ROW_COUNT;

    IF rows_deleted = 0 THEN
        RETURN json_build_object('success', false, 'message', format('%s has no access to %s', user_email, contributor_email));
    END IF;

    RETURN json_build_object('success', true, 'message', format('Access revoked: %s can no longer view %s', user_email, contributor_email));
END;
$function$;

-- Only the dashboard's service client lists unregistered contributors.
REVOKE EXECUTE ON FUNCTION public.list_unregistered_contributors() FROM authenticated;

-- 4. Direct writes. The dashboard writes contributions and emails with the service
-- key. Profile email decides which data a user can see, so users cannot edit it.
REVOKE UPDATE ON public.fund_contributions FROM anon, authenticated;
REVOKE UPDATE (email) ON public.user_profiles FROM authenticated;
