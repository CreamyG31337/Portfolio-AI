CREATE OR REPLACE FUNCTION public.check_trade_symbol()
 RETURNS trigger
 LANGUAGE plpgsql
 SET search_path TO 'public'
AS $function$
-- Canadian listings are stored with their suffix (XHAK.TO). The bare symbol is often a different
-- US security, and the app reads a bare CAD trade as the Canadian one, so a purchase in CAD under
-- a bare symbol is always wrong: it needs either the suffix or USD. A US holding may be sold for
-- CAD, even one that was never bought (a spin-off), unless the fund has the Canadian listing.
BEGIN
  IF NEW.currency IS DISTINCT FROM 'CAD' OR NEW.ticker !~ '^[A-Za-z0-9]+$' THEN
    RETURN NEW;
  END IF;
  IF TG_OP = 'UPDATE' AND NEW.ticker = OLD.ticker AND NEW.currency = OLD.currency
     AND NEW.action IS NOT DISTINCT FROM OLD.action THEN
    RETURN NEW;
  END IF;
  IF NEW.action = 'SELL' AND NOT EXISTS (
    SELECT 1 FROM trade_log
    WHERE fund = NEW.fund AND id <> NEW.id
      AND ticker IN (NEW.ticker || '.TO', NEW.ticker || '.V', NEW.ticker || '.NE', NEW.ticker || '.CN')
  ) THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION '% is in CAD but has no exchange suffix', NEW.ticker
    USING ERRCODE = 'check_violation',
          HINT = 'Use the Canadian symbol (for example ' || NEW.ticker
                 || '.TO), or enter a US-listed security in USD. In Python, call '
                 || 'utils.ticker_utils.normalize_ticker_symbol first.';
END;
$function$;
CREATE OR REPLACE TRIGGER trg_trade_log_check_symbol
  BEFORE INSERT OR UPDATE OF ticker, currency, action ON public.trade_log
  FOR EACH ROW EXECUTE FUNCTION check_trade_symbol();
