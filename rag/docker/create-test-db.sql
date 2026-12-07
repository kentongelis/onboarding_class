-- Runs once, the first time the container starts. Tests use this DB so they never touch dev data.
CREATE DATABASE handbook_test OWNER handbook;
