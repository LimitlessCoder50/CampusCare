-- Migration: Allow Supply Office to decline a Maintenance parts/replacement request
ALTER TABLE public.parts_requests
    DROP CONSTRAINT IF EXISTS parts_requests_status_check;

ALTER TABLE public.parts_requests
    ADD CONSTRAINT parts_requests_status_check
    CHECK (status IN (
        'pending_supply',
        'awaiting_budget',
        'budget_approved',
        'ordered',
        'arrived',
        'issued',
        'claimed',
        'stocked',
        'supply_rejected',
        'budget_rejected',
        'cancelled'
    ));
