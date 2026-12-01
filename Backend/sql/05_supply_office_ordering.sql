-- CampusCare V1 — Move Order Placement from Budget Office to Supply Office
-- Run once in Supabase SQL Editor on existing databases that already ran 01-04.

ALTER TABLE public.parts_requests
    DROP CONSTRAINT IF EXISTS parts_requests_status_check;

ALTER TABLE public.parts_requests
    ADD CONSTRAINT parts_requests_status_check
    CHECK (status IN ('pending_supply', 'awaiting_budget', 'budget_approved', 'ordered', 'arrived', 'issued', 'budget_rejected', 'cancelled'));

ALTER TABLE public.budget_requests
    DROP CONSTRAINT IF EXISTS budget_requests_status_check;

UPDATE public.budget_requests
SET status = 'approved'
WHERE status = 'approved_ordered';

ALTER TABLE public.budget_requests
    ADD CONSTRAINT budget_requests_status_check
    CHECK (status IN ('pending', 'approved', 'rejected'));
