PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS game_chats (
    chat_id INTEGER PRIMARY KEY,
    next_season_at INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS game_players (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    display_name TEXT NOT NULL,
    last_draw_at INTEGER,
    PRIMARY KEY (chat_id, user_id)
);

CREATE TABLE IF NOT EXISTS game_player_usernames (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    username TEXT NOT NULL,
    PRIMARY KEY (chat_id, user_id)
);

CREATE INDEX IF NOT EXISTS game_player_usernames_lookup
ON game_player_usernames(chat_id, username);

CREATE TABLE IF NOT EXISTS game_inventory (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    code TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity >= 0),
    PRIMARY KEY (chat_id, user_id, code)
);

CREATE TABLE IF NOT EXISTS game_seasons (
    chat_id INTEGER NOT NULL,
    ends_at INTEGER NOT NULL,
    ranks TEXT NOT NULL,
    delivered INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, ends_at)
);

CREATE TABLE IF NOT EXISTS game_progress (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    attempts INTEGER NOT NULL CHECK (attempts BETWEEN 0 AND 5),
    refill_at INTEGER NOT NULL,
    theft_streak INTEGER NOT NULL,
    last_theft INTEGER NOT NULL,
    aggressor_until INTEGER NOT NULL,
    casino_streak INTEGER NOT NULL,
    casino_ready_at INTEGER NOT NULL,
    ludik_until INTEGER NOT NULL,
    PRIMARY KEY (chat_id, user_id)
);

CREATE TABLE IF NOT EXISTS game_daily (
    chat_id INTEGER PRIMARY KEY,
    day TEXT NOT NULL,
    raids INTEGER NOT NULL,
    bank TEXT
);

CREATE TABLE IF NOT EXISTS bot_messages (
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    sent_at INTEGER NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);

CREATE INDEX IF NOT EXISTS bot_messages_sent_at ON bot_messages(sent_at);

CREATE TABLE IF NOT EXISTS loot_commands (
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    sent_at INTEGER NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);

CREATE INDEX IF NOT EXISTS loot_commands_sent_at ON loot_commands(sent_at);

CREATE TABLE IF NOT EXISTS game_events (
    event_id TEXT PRIMARY KEY,
    started_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS game_event_chats (
    event_id TEXT NOT NULL,
    chat_id INTEGER NOT NULL,
    recipients INTEGER NOT NULL,
    delivered INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (event_id, chat_id)
);
