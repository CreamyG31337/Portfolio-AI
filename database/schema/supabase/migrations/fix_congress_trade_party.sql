-- congress_trades.party disagrees with politicians.party on some rows (every Ashley Hinson trade
-- says Democrat, and most of Max Miller's). The politicians table is right. Safe to run again.
UPDATE public.congress_trades t
SET party = p.party
FROM public.politicians p
WHERE p.id = t.politician_id
  AND p.party IS NOT NULL
  AND t.party IS DISTINCT FROM p.party;
