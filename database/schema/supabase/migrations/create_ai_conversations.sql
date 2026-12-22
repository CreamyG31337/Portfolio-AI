-- AI Assistant: many saved conversations per user, replacing the single transcript per fund in
-- ai_assistant_chats. That table is copied from and then left alone.
CREATE TABLE IF NOT EXISTS public.ai_conversations (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES public.user_profiles (user_id) ON DELETE CASCADE,
  fund TEXT NOT NULL CHECK (length(trim(fund)) > 0),
  title TEXT NOT NULL DEFAULT 'New chat',
  pinned BOOLEAN NOT NULL DEFAULT false,
  model TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ai_conversations_user
  ON public.ai_conversations (user_id, pinned DESC, updated_at DESC);

CREATE TABLE IF NOT EXISTS public.ai_conversation_messages (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  seq BIGINT GENERATED ALWAYS AS IDENTITY,
  conversation_id UUID NOT NULL REFERENCES public.ai_conversations (id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
  content TEXT NOT NULL DEFAULT '',
  label TEXT,
  status TEXT NOT NULL DEFAULT 'complete'
    CHECK (status IN ('running', 'complete', 'stopped', 'interrupted', 'failed')),
  error TEXT,
  model TEXT,
  steps JSONB NOT NULL DEFAULT '[]'::jsonb,
  superseded BOOLEAN NOT NULL DEFAULT false,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON COLUMN public.ai_conversation_messages.label IS
  'Short text to show instead of a long generated prompt, e.g. "Deep dive: NVDA"';
COMMENT ON COLUMN public.ai_conversation_messages.superseded IS
  'Replaced by a retry or an edit; kept, but not shown or sent to the model';

CREATE INDEX IF NOT EXISTS idx_ai_conversation_messages_conversation
  ON public.ai_conversation_messages (conversation_id, seq);

-- Only the Flask server reads and writes these, with the service role, after checking the user.
ALTER TABLE public.ai_conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ai_conversation_messages ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.ai_conversations, public.ai_conversation_messages FROM anon, authenticated;
GRANT ALL ON public.ai_conversations, public.ai_conversation_messages TO service_role;

-- Bring over the existing transcripts once.
WITH moved AS (
  INSERT INTO public.ai_conversations (user_id, fund, title, model, created_at, updated_at)
  SELECT user_id, fund, left(coalesce(messages->0->>'content', 'Earlier chat'), 60), model,
         created_at, updated_at
  FROM public.ai_assistant_chats
  WHERE jsonb_array_length(messages) > 0
    AND NOT EXISTS (SELECT 1 FROM public.ai_conversations)
  RETURNING id, user_id, fund
)
INSERT INTO public.ai_conversation_messages (conversation_id, role, content, model, created_at)
SELECT moved.id, turn.value->>'role', turn.value->>'content', old.model,
       coalesce((turn.value->>'ts')::timestamptz, old.updated_at)
FROM moved
JOIN public.ai_assistant_chats old USING (user_id, fund)
CROSS JOIN LATERAL jsonb_array_elements(old.messages) WITH ORDINALITY AS turn(value, position)
ORDER BY moved.id, turn.position;
