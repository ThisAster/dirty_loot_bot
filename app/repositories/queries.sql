-- name: begin_immediate
BEGIN IMMEDIATE;

-- name: set_active
INSERT INTO game_chats(chat_id, next_season_at, active) VALUES (?, ?, ?)
ON CONFLICT(chat_id) DO UPDATE SET active = excluded.active;

-- name: player
SELECT p.display_name, u.username
FROM game_players p LEFT JOIN game_player_usernames u USING (chat_id, user_id)
WHERE p.chat_id = ? AND p.user_id = ?;

-- name: username_candidates
SELECT p.user_id, p.display_name, u.username
FROM game_player_usernames u JOIN game_players p USING (chat_id, user_id)
WHERE u.chat_id = ? AND u.username = ?;

-- name: due_seasons
SELECT chat_id FROM game_chats WHERE active = 1 AND next_season_at <= ?;

-- name: pending_seasons
SELECT s.chat_id, s.ends_at, s.ranks
FROM game_seasons s JOIN game_chats c USING (chat_id)
WHERE s.delivered = 0 AND c.active = 1
ORDER BY s.ends_at;

-- name: mark_delivered
UPDATE game_seasons SET delivered = 1 WHERE chat_id = ? AND ends_at = ?;

-- name: register
INSERT INTO game_players(chat_id, user_id, display_name) VALUES (?, ?, ?)
ON CONFLICT(chat_id, user_id) DO UPDATE SET display_name = excluded.display_name;

-- name: save_username
INSERT INTO game_player_usernames(chat_id, user_id, username) VALUES (?, ?, ?)
ON CONFLICT(chat_id, user_id) DO UPDATE SET username = excluded.username;

-- name: delete_username
DELETE FROM game_player_usernames WHERE chat_id = ? AND user_id = ?;

-- name: inventory
SELECT code, quantity FROM game_inventory WHERE chat_id = ? AND user_id = ?;

-- name: progress
SELECT attempts, refill_at, theft_streak, last_theft, aggressor_until, casino_streak,
       casino_ready_at, ludik_until
FROM game_progress WHERE chat_id = ? AND user_id = ?;

-- name: save_progress
INSERT INTO game_progress (
    chat_id, user_id, attempts, refill_at, theft_streak, last_theft, aggressor_until, casino_streak,
    casino_ready_at, ludik_until
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(chat_id, user_id) DO UPDATE SET
    attempts = excluded.attempts, refill_at = excluded.refill_at, theft_streak = excluded.theft_streak,
    last_theft = excluded.last_theft, aggressor_until = excluded.aggressor_until,
    casino_streak = excluded.casino_streak, casino_ready_at = excluded.casino_ready_at,
    ludik_until = excluded.ludik_until;

-- name: daily
SELECT raids, bank FROM game_daily WHERE chat_id = ? AND day = ?;

-- name: save_daily
INSERT INTO game_daily(chat_id, day, raids, bank) VALUES (?, ?, ?, ?)
ON CONFLICT(chat_id) DO UPDATE SET day = excluded.day, raids = excluded.raids, bank = excluded.bank;

-- name: add_inventory
INSERT INTO game_inventory(chat_id, user_id, code, quantity) VALUES (?, ?, ?, ?)
ON CONFLICT(chat_id, user_id, code) DO UPDATE SET quantity = quantity + excluded.quantity;

-- name: subtract_inventory
UPDATE game_inventory SET quantity = quantity + ? WHERE chat_id = ? AND user_id = ? AND code = ?;

-- name: delete_empty_inventory
DELETE FROM game_inventory WHERE chat_id = ? AND user_id = ? AND code = ? AND quantity = 0;

-- name: last_draw
SELECT last_draw_at FROM game_players WHERE chat_id = ? AND user_id = ?;

-- name: update_last_draw
UPDATE game_players SET last_draw_at = ? WHERE chat_id = ? AND user_id = ?;

-- name: ensure_chat
INSERT OR IGNORE INTO game_chats(chat_id, next_season_at) VALUES (?, ?);

-- name: ranking
SELECT p.user_id, p.display_name, COUNT(*), SUM(i.quantity)
FROM game_players p JOIN game_inventory i USING (chat_id, user_id)
WHERE p.chat_id = ? AND i.code != ?
GROUP BY p.user_id, p.display_name
ORDER BY COUNT(*) DESC, SUM(i.quantity) DESC, p.user_id ASC
LIMIT 10;

-- name: next_season
SELECT next_season_at FROM game_chats WHERE chat_id = ? AND active = 1;

-- name: close_season
INSERT INTO game_seasons(chat_id, ends_at, ranks) VALUES (?, ?, ?);

-- name: schedule_next_season
UPDATE game_chats SET next_season_at = ? WHERE chat_id = ?;

-- name: record_bot_message
INSERT OR IGNORE INTO bot_messages(chat_id, message_id, sent_at) VALUES (?, ?, ?);

-- name: bot_messages_before
SELECT chat_id, message_id FROM bot_messages WHERE sent_at < ? ORDER BY sent_at;

-- name: forget_bot_message
DELETE FROM bot_messages WHERE chat_id = ? AND message_id = ?;

-- name: forget_expired_bot_messages
DELETE FROM bot_messages WHERE sent_at <= ?;

-- name: record_loot_command
INSERT OR IGNORE INTO loot_commands(chat_id, message_id, sent_at) VALUES (?, ?, ?);

-- name: loot_commands_before
SELECT chat_id, message_id FROM loot_commands WHERE sent_at < ? ORDER BY sent_at;

-- name: forget_loot_command
DELETE FROM loot_commands WHERE chat_id = ? AND message_id = ?;

-- name: forget_expired_loot_commands
DELETE FROM loot_commands WHERE sent_at <= ?;

-- name: start_event
INSERT OR IGNORE INTO game_events(event_id, started_at) VALUES (?, ?);

-- name: active_event_players
SELECT p.chat_id, p.user_id FROM game_players p
JOIN game_chats c USING (chat_id)
WHERE c.active = 1 ORDER BY p.chat_id, p.user_id;

-- name: record_event_chat
INSERT INTO game_event_chats(event_id, chat_id, recipients) VALUES (?, ?, ?);

-- name: pending_event_chats
SELECT e.chat_id, e.recipients FROM game_event_chats e
JOIN game_chats c USING (chat_id)
WHERE e.event_id = ? AND e.delivered = 0 AND c.active = 1
ORDER BY e.chat_id;

-- name: mark_event_delivered
UPDATE game_event_chats SET delivered = 1 WHERE event_id = ? AND chat_id = ?;
