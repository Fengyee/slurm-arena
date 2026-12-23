-- The latest document of each kind (status, leaderboard). Nothing else is kept.
CREATE TABLE IF NOT EXISTS documents (kind TEXT PRIMARY KEY, body TEXT NOT NULL);
