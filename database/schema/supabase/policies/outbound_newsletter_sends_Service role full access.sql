CREATE POLICY "Service role full access outbound_newsletter_sends"
    ON "outbound_newsletter_sends"
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);
