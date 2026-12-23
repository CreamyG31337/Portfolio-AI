CREATE OR REPLACE TRIGGER trg_trade_log_check_symbol
  BEFORE INSERT OR UPDATE OF ticker, currency, action ON public.trade_log
  FOR EACH ROW EXECUTE FUNCTION check_trade_symbol();
