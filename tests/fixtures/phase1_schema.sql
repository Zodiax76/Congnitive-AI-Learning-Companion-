-- The Phase 1 monolith's database schema (app/db.py at commit 186d7c5), used to test the migration.

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    display_name TEXT NOT NULL,
    bio TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS lessons (
    id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL,
    source_type TEXT NOT NULL,          -- youtube | audio | video | pdf | text | sample
    source_ref TEXT NOT NULL,           -- URL, or stored file name
    status TEXT NOT NULL,               -- queued | extracting | analyzing | ready | failed
    status_detail TEXT NOT NULL DEFAULT '',
    engine TEXT NOT NULL DEFAULT '',    -- ollama | offline
    segments TEXT NOT NULL DEFAULT '[]',
    analysis TEXT NOT NULL DEFAULT '{}',
    notes_md TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS lesson_chat (
    id INTEGER PRIMARY KEY,
    lesson_id INTEGER NOT NULL REFERENCES lessons(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    role TEXT NOT NULL,                 -- user | assistant
    content TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS quiz_questions (
    id INTEGER PRIMARY KEY,
    lesson_id INTEGER NOT NULL REFERENCES lessons(id),
    concept TEXT NOT NULL,
    question TEXT NOT NULL,
    options TEXT NOT NULL,
    answer_index INTEGER NOT NULL,
    explanation TEXT NOT NULL,
    bloom TEXT NOT NULL DEFAULT 'remember'
);
CREATE TABLE IF NOT EXISTS quiz_attempts (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    question_id INTEGER NOT NULL REFERENCES quiz_questions(id),
    chosen INTEGER NOT NULL,
    correct INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS flashcards (
    id INTEGER PRIMARY KEY,
    lesson_id INTEGER NOT NULL REFERENCES lessons(id),
    concept TEXT NOT NULL,
    front TEXT NOT NULL,
    back TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS card_reviews (
    user_id INTEGER NOT NULL REFERENCES users(id),
    card_id INTEGER NOT NULL REFERENCES flashcards(id),
    ease REAL NOT NULL,
    interval_days REAL NOT NULL,
    reps INTEGER NOT NULL,
    last_grade INTEGER NOT NULL,
    due_at REAL NOT NULL,
    PRIMARY KEY (user_id, card_id)
);
CREATE TABLE IF NOT EXISTS explanations (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    lesson_id INTEGER NOT NULL REFERENCES lessons(id),
    concept TEXT NOT NULL,
    text TEXT NOT NULL,
    score INTEGER NOT NULL,
    feedback TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS connections (
    user_id INTEGER NOT NULL REFERENCES users(id),
    peer_id INTEGER NOT NULL REFERENCES users(id),
    created_at REAL NOT NULL,
    PRIMARY KEY (user_id, peer_id)
);
CREATE TABLE IF NOT EXISTS study_groups (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    owner_id INTEGER NOT NULL REFERENCES users(id),
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS group_members (
    group_id INTEGER NOT NULL REFERENCES study_groups(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    joined_at REAL NOT NULL,
    PRIMARY KEY (group_id, user_id)
);
CREATE TABLE IF NOT EXISTS shares (
    id INTEGER PRIMARY KEY,
    lesson_id INTEGER NOT NULL REFERENCES lessons(id),
    from_user_id INTEGER NOT NULL REFERENCES users(id),
    group_id INTEGER REFERENCES study_groups(id),
    to_user_id INTEGER REFERENCES users(id),
    note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS group_messages (
    id INTEGER PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES study_groups(id),
    user_id INTEGER REFERENCES users(id),   -- NULL means the AI companion
    content TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS connection_requests (
    id INTEGER PRIMARY KEY,
    requester_id INTEGER NOT NULL REFERENCES users(id),
    addressee_id INTEGER NOT NULL REFERENCES users(id),
    status TEXT NOT NULL,               -- pending | accepted | declined
    created_at REAL NOT NULL,
    responded_at REAL,
    UNIQUE (requester_id, addressee_id)
);
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY,
    user_low INTEGER NOT NULL REFERENCES users(id),    -- smaller user id of the pair
    user_high INTEGER NOT NULL REFERENCES users(id),
    created_at REAL NOT NULL,
    UNIQUE (user_low, user_high)
);
CREATE TABLE IF NOT EXISTS direct_messages (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
    sender_id INTEGER NOT NULL REFERENCES users(id),
    body TEXT NOT NULL,
    created_at REAL NOT NULL,
    read_at REAL
);
CREATE TABLE IF NOT EXISTS chunk_embeddings (
    lesson_id INTEGER NOT NULL REFERENCES lessons(id),
    idx INTEGER NOT NULL,
    loc TEXT NOT NULL,
    text TEXT NOT NULL,
    vector BLOB NOT NULL,               -- float32, L2-normalised
    PRIMARY KEY (lesson_id, idx)
);
CREATE INDEX IF NOT EXISTS idx_dm_conversation ON direct_messages(conversation_id, id);
CREATE INDEX IF NOT EXISTS idx_shares_lesson ON shares(lesson_id);

ALTER TABLE shares ADD COLUMN permission TEXT NOT NULL DEFAULT 'view';
ALTER TABLE lessons ADD COLUMN provenance TEXT NOT NULL DEFAULT '{}';
ALTER TABLE lessons ADD COLUMN source_sha256 TEXT NOT NULL DEFAULT '';
