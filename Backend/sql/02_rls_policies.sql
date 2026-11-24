-- ============================================================================
-- CampusCare V1 — Supabase Row Level Security (RLS) & Storage Bucket Setup
-- Note: FastAPI uses SUPABASE_SERVICE_ROLE_KEY on the server, while direct
-- client access via anon/authenticated JWT is tightly restricted below.
-- ============================================================================

ALTER TABLE public.users                   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.maintenance_personnel   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.admins                  ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.registration_otps       ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.categories              ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.maintenance_specialties ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.maintenance_invitations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.password_reset_tokens   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tickets                 ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ticket_updates          ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.notification_logs       ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.audit_logs              ENABLE ROW LEVEL SECURITY;

-- Account tables: authenticated users can read ONLY their own record
CREATE POLICY users_select_self ON public.users
    FOR SELECT TO authenticated
    USING (auth.uid() = id);

CREATE POLICY maintenance_select_self ON public.maintenance_personnel
    FOR SELECT TO authenticated
    USING (auth.uid() = id);

CREATE POLICY admins_select_self ON public.admins
    FOR SELECT TO authenticated
    USING (auth.uid() = id);

-- Categories: readable by authenticated users
CREATE POLICY categories_select_authenticated ON public.categories
    FOR SELECT TO authenticated
    USING (is_active = TRUE);

-- Sensitive internal/security tables (registration_otps, maintenance_invitations,
-- password_reset_tokens, notification_logs, audit_logs) have NO public/authenticated
-- client policies — they are strictly accessible only by FastAPI via service_role.
-- In particular, audit_logs has zero UPDATE or DELETE policies to enforce immutability.

-- Storage bucket for ticket evidence & resolution proof photos
INSERT INTO storage.buckets (id, name, public)
VALUES ('ticket-photos', 'ticket-photos', FALSE)
ON CONFLICT (id) DO NOTHING;