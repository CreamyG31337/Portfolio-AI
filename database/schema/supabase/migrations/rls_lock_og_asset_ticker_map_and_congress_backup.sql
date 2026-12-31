-- Migration: rls_lock_og_asset_ticker_map_and_congress_backup
-- Applied to prod: 2026-12-31
-- Purpose: Clear the Supabase "rls_disabled_in_public" critical advisory.
--          All og_asset_ticker_map callers use the service role; nothing in the
--          app reads the congress backup (only the July 2026 rollback helper).
--
-- Rollback (per table):
--   ALTER TABLE public.<table> DISABLE ROW LEVEL SECURITY;
--   DROP POLICY IF EXISTS "Allow service role full access" ON public.<table>;

DROP POLICY IF EXISTS "Allow service role full access" ON public.og_asset_ticker_map;
CREATE POLICY "Allow service role full access" ON public.og_asset_ticker_map
    FOR ALL TO service_role USING (true) WITH CHECK (true);
ALTER TABLE public.og_asset_ticker_map ENABLE ROW LEVEL SECURITY;

-- Prod-only backup table; absent on fresh installs.
DO $$
BEGIN
    IF to_regclass('public.congress_trades_backup_20260717_prescrape') IS NOT NULL THEN
        DROP POLICY IF EXISTS "Allow service role full access" ON public.congress_trades_backup_20260717_prescrape;
        CREATE POLICY "Allow service role full access" ON public.congress_trades_backup_20260717_prescrape
            FOR ALL TO service_role USING (true) WITH CHECK (true);
        ALTER TABLE public.congress_trades_backup_20260717_prescrape ENABLE ROW LEVEL SECURITY;
    END IF;
END $$;
