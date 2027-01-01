CREATE POLICY "Service role full access outbound_newsletter_types"
    ON "outbound_newsletter_types"
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);
