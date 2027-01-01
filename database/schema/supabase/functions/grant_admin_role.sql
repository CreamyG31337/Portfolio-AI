CREATE OR REPLACE FUNCTION public.grant_admin_role(user_email text)
 RETURNS json LANGUAGE sql SECURITY DEFINER SET search_path TO 'public'
AS $function$ SELECT set_user_role(user_email, 'admin'); $function$;
