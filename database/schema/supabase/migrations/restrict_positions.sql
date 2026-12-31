-- Migration: restrict_positions
-- Purpose: latest_positions follows each user's fund access, like portfolio_positions.
-- Rollback:
--   ALTER VIEW public.latest_positions RESET (security_invoker);
--   GRANT SELECT ON public.latest_positions TO anon;

ALTER VIEW public.latest_positions SET (security_invoker = true);
REVOKE ALL ON public.latest_positions FROM anon;

COMMENT ON VIEW public.latest_positions IS
    'Latest portfolio positions. Runs with the caller''s permissions, so RLS on portfolio_positions applies.';
