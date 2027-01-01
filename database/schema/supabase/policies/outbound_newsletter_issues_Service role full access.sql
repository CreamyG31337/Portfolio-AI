CREATE POLICY "Service role full access outbound_newsletter_issues"
    ON "outbound_newsletter_issues"
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);
