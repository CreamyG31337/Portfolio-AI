CREATE POLICY "Service role full access user_newsletter_subscriptions"
    ON "user_newsletter_subscriptions"
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);
