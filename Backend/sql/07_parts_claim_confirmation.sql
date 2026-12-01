-- Migration: Add claimed confirmation status and timestamp for Maintenance parts pickup
ALTER TABLE public.parts_requests
    ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ;

ALTER TABLE public.parts_requests
    DROP CONSTRAINT IF EXISTS parts_requests_status_check;

ALTER TABLE public.parts_requests
    ADD CONSTRAINT parts_requests_status_check
    CHECK (status IN ('pending_supply', 'awaiting_budget', 'budget_approved', 'ordered', 'arrived', 'issued', 'claimed', 'budget_rejected', 'cancelled'));
