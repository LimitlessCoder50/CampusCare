-- ============================================================================
-- CampusCare V1 — Seed Data (EVSU-OC Categories)
-- ============================================================================

INSERT INTO public.categories (name, description, is_active) VALUES
    ('Electrical', 'Wiring, outlets, circuit breakers, switches, and campus lighting fixtures', TRUE),
    ('HVAC / Air Conditioning', 'Aircon units, cooling systems, ventilation, and exhaust fans', TRUE),
    ('IT & Computer Lab', 'Desktop PCs, monitors, network ports, projectors, and lab peripherals', TRUE),
    ('Plumbing', 'Faucets, sinks, restrooms, water lines, and drainage issues', TRUE),
    ('Furniture & Carpentry', 'Desks, armchairs, doors, locks, windows, whiteboards, and cabinets', TRUE),
    ('Civil & Structural', 'Roof leaks, ceiling tiles, walls, flooring, and walkways', TRUE),
    ('General Facilities', 'Other campus equipment or facility concerns not listed above', TRUE)
ON CONFLICT (name) DO NOTHING;

INSERT INTO public.departments (code, name, is_active) VALUES
    ('COE', 'College of Engineering', TRUE),
    ('CCS', 'College of Computer Studies', TRUE),
    ('COED', 'College of Education', TRUE),
    ('CAS', 'College of Arts & Sciences', TRUE),
    ('ADMIN', 'Administration & General Services', TRUE)
ON CONFLICT (code) DO NOTHING;

-- ============================================================================
-- Initial Administrator Setup Guide:
-- 1. Create the Admin user in Supabase Dashboard -> Authentication -> Users
--    (e.g., admin@gmail.com or admin@evsu.edu.ph with Auto Confirm User = ON).
-- 2. Copy the created User UID and run:
--
-- INSERT INTO public.admins (id, first_name, middle_name, last_name, email, is_active)
-- VALUES (
--     'PASTE-AUTH-USER-UUID-HERE',
--     'System',
--     NULL,
--     'Administrator',
--     'admin@gmail.com',
--     TRUE
-- );
-- ============================================================================

