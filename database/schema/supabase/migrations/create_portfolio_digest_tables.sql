-- Migration: create_portfolio_digest_tables
-- Purpose: Tables for the opt-in portfolio digest email. Used by the server only.

-- Table: outbound_newsletter_types
-- Catalog of outbound email products (portfolio digest, future types).
CREATE TABLE public.outbound_newsletter_types (
    id UUID NOT NULL DEFAULT uuid_generate_v4(),
    slug TEXT NOT NULL,
    display_name TEXT NOT NULL,
    description TEXT,
    is_active BOOLEAN NOT NULL DEFAULT true,
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    default_cadence TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (id)
);

CREATE UNIQUE INDEX outbound_newsletter_types_slug_key ON public.outbound_newsletter_types (slug);
CREATE INDEX outbound_newsletter_types_is_active_idx ON public.outbound_newsletter_types (is_active);

ALTER TABLE public.outbound_newsletter_types ENABLE ROW LEVEL SECURITY;

INSERT INTO public.outbound_newsletter_types (id, slug, display_name, description, is_active, config, default_cadence)
VALUES (
    'd1111111-1111-4111-8111-111111111111'::uuid,
    'portfolio_digest',
    'Portfolio digest',
    'Personalized portfolio KPIs, movers, and market brief',
    true,
    '{"ttl_days": 7, "builder": "portfolio_v1", "mailgun_tag": "portfolio_digest"}'::jsonb,
    'weekly'
);

-- Table: outbound_newsletter_issues (one row per send wave)
CREATE TABLE public.outbound_newsletter_issues (
    id UUID NOT NULL DEFAULT uuid_generate_v4(),
    newsletter_type_id UUID NOT NULL,
    triggered_by TEXT NOT NULL DEFAULT 'scheduler',
    status TEXT NOT NULL DEFAULT 'draft',
    sent_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (id),
    CONSTRAINT outbound_newsletter_issues_newsletter_type_id_fkey
        FOREIGN KEY (newsletter_type_id) REFERENCES public.outbound_newsletter_types (id) ON DELETE CASCADE,
    CONSTRAINT outbound_newsletter_issues_status_check CHECK (
        status = ANY (ARRAY['draft'::text, 'sending'::text, 'completed'::text, 'failed'::text])
    )
);

CREATE INDEX outbound_newsletter_issues_type_sent_idx ON public.outbound_newsletter_issues (newsletter_type_id, sent_at DESC);
CREATE INDEX outbound_newsletter_issues_expires_idx ON public.outbound_newsletter_issues (expires_at);

ALTER TABLE public.outbound_newsletter_issues ENABLE ROW LEVEL SECURITY;

-- Table: outbound_newsletter_sends (per recipient per issue)
CREATE TABLE public.outbound_newsletter_sends (
    id UUID NOT NULL DEFAULT uuid_generate_v4(),
    issue_id UUID NOT NULL,
    user_id UUID NOT NULL,
    email TEXT NOT NULL,
    mailgun_message_id TEXT,
    status TEXT NOT NULL DEFAULT 'queued',
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (id),
    CONSTRAINT outbound_newsletter_sends_issue_id_fkey
        FOREIGN KEY (issue_id) REFERENCES public.outbound_newsletter_issues (id) ON DELETE CASCADE,
    CONSTRAINT outbound_newsletter_sends_user_id_fkey
        FOREIGN KEY (user_id) REFERENCES public.user_profiles (user_id) ON DELETE CASCADE,
    CONSTRAINT outbound_newsletter_sends_status_check CHECK (
        status = ANY (ARRAY['queued'::text, 'sent'::text, 'failed'::text])
    )
);

CREATE INDEX outbound_newsletter_sends_issue_id_idx ON public.outbound_newsletter_sends (issue_id);
CREATE INDEX outbound_newsletter_sends_user_id_idx ON public.outbound_newsletter_sends (user_id);

ALTER TABLE public.outbound_newsletter_sends ENABLE ROW LEVEL SECURITY;

-- Table: user_newsletter_subscriptions
CREATE TABLE public.user_newsletter_subscriptions (
    id UUID NOT NULL DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL,
    newsletter_type_id UUID NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT true,
    cadence TEXT NOT NULL DEFAULT 'weekly',
    subscribed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_sent_at TIMESTAMPTZ,
    PRIMARY KEY (id),
    CONSTRAINT user_newsletter_subscriptions_cadence_check CHECK (
        cadence = ANY (ARRAY['daily'::text, 'weekly'::text, 'biweekly'::text, 'monthly'::text])
    ),
    CONSTRAINT user_newsletter_subscriptions_newsletter_type_id_fkey
        FOREIGN KEY (newsletter_type_id) REFERENCES public.outbound_newsletter_types (id) ON DELETE CASCADE,
    CONSTRAINT user_newsletter_subscriptions_user_id_fkey
        FOREIGN KEY (user_id) REFERENCES public.user_profiles (user_id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX user_newsletter_subscriptions_user_type_key
    ON public.user_newsletter_subscriptions (user_id, newsletter_type_id);
CREATE INDEX user_newsletter_subscriptions_user_id_idx ON public.user_newsletter_subscriptions (user_id);
CREATE INDEX user_newsletter_subscriptions_active_due_idx
    ON public.user_newsletter_subscriptions (newsletter_type_id, is_active)
    WHERE is_active = true;

ALTER TABLE public.user_newsletter_subscriptions ENABLE ROW LEVEL SECURITY;

-- Server only: the dashboard filters by the signed-in user.
CREATE POLICY "Service role full access outbound_newsletter_types" ON public.outbound_newsletter_types
    FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "Service role full access outbound_newsletter_issues" ON public.outbound_newsletter_issues
    FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "Service role full access outbound_newsletter_sends" ON public.outbound_newsletter_sends
    FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "Service role full access user_newsletter_subscriptions" ON public.user_newsletter_subscriptions
    FOR ALL TO service_role USING (true) WITH CHECK (true);
REVOKE ALL ON public.outbound_newsletter_types, public.outbound_newsletter_issues, public.outbound_newsletter_sends, public.user_newsletter_subscriptions
    FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.outbound_newsletter_types, public.outbound_newsletter_issues, public.outbound_newsletter_sends, public.user_newsletter_subscriptions
    TO service_role;
