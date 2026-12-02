-- ============================================================================
-- Migration 14: Android SMS Gateway Idempotency & Retry Logs (public.sms_logs)
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.sms_logs (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    idempotency_key    TEXT NOT NULL UNIQUE,
    ticket_id          UUID REFERENCES public.tickets(id) ON DELETE SET NULL,
    event_type         TEXT NOT NULL CHECK (length(trim(event_type)) > 0),
    recipient_masked   TEXT NOT NULL,
    status             TEXT NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'sent', 'failed_permanent', 'skipped')),
    attempt_count      INT NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    gateway_message_id TEXT,
    last_error         TEXT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_sms_logs_ticket_created
    ON public.sms_logs (ticket_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_sms_logs_status_created
    ON public.sms_logs (status, created_at DESC);

-- Row Level Security (strictly server-only via FastAPI service_role)
ALTER TABLE public.sms_logs ENABLE ROW LEVEL SECURITY;
