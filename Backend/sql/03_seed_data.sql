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

INSERT INTO public.buildings (name, code, is_active) VALUES
    ('Outdoor / Campus Grounds', 'GROUNDS', TRUE),
    ('Supply Office Building', 'SUPPLY', TRUE),
    ('Administration Building', 'ADMIN', TRUE),
    ('IT Building', 'IT', TRUE),
    ('Engineering Building', 'ENG', TRUE)
ON CONFLICT ((lower(trim(name)))) DO NOTHING;

INSERT INTO public.rooms (building_id, name, is_active)
SELECT b.id, r.room_name, TRUE
FROM (
    VALUES
        ('Outdoor / Campus Grounds', 'Main Gate'),
        ('Outdoor / Campus Grounds', 'Quadrangle'),
        ('Outdoor / Campus Grounds', 'Covered Court'),
        ('Supply Office Building', 'Supply Storeroom'),
        ('Administration Building', 'Main Lobby'),
        ('Administration Building', 'Registrar Office'),
        ('IT Building', 'Room 101'),
        ('IT Building', 'Room 201'),
        ('IT Building', 'Computer Lab 1'),
        ('Engineering Building', 'Engineering Office'),
        ('Engineering Building', 'Room 101')
) AS r(building_name, room_name)
JOIN public.buildings b ON lower(trim(b.name)) = lower(trim(r.building_name))
ON CONFLICT (building_id, (lower(trim(name)))) DO NOTHING;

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

