"""Conversation history in SQLite."""
import json
import uuid

from app import db


def ensure_conversation(conversation_id: str | None, first_question: str) -> str:
    cid = conversation_id or str(uuid.uuid4())
    if not db.one('SELECT id FROM conversations WHERE id=?', (cid,)):
        title = first_question.strip().replace('\n', ' ')[:80]
        db.execute('INSERT INTO conversations(id,title,created_at,updated_at) VALUES (?,?,?,?)',
                   (cid, title, db.now(), db.now()))
    return cid


def history(conversation_id: str, turns: int) -> list[dict]:
    if turns <= 0:
        return []
    rs = db.rows('SELECT role,content FROM (SELECT id,role,content FROM messages WHERE conversation_id=? '
                 'ORDER BY id DESC LIMIT ?) ORDER BY id ASC', (conversation_id, turns * 2))
    return rs


def save_turn(conversation_id: str, question: str, answer: str, sources: list, status: str, request_id: str):
    with db.connection() as conn:
        conn.execute('INSERT INTO messages(conversation_id,role,content,created_at,request_id) VALUES (?,?,?,?,?)',
                     (conversation_id, 'user', question, db.now(), request_id))
        conn.execute('INSERT INTO messages(conversation_id,role,content,sources,status,request_id,created_at) '
                     'VALUES (?,?,?,?,?,?,?)', (conversation_id, 'assistant', answer, json.dumps(sources), status,
                                                request_id, db.now()))
        conn.execute('UPDATE conversations SET updated_at=? WHERE id=?', (db.now(), conversation_id))


def list_conversations(limit: int = 50) -> list[dict]:
    return db.rows('SELECT c.id,c.title,c.created_at,c.updated_at,(SELECT count(*) FROM messages m '
                   'WHERE m.conversation_id=c.id) AS message_count FROM conversations c '
                   'ORDER BY c.updated_at DESC LIMIT ?', (limit,))


def list_messages(conversation_id: str) -> list[dict]:
    msgs = db.rows('SELECT role,content,sources,status,request_id,created_at FROM messages '
                   'WHERE conversation_id=? ORDER BY id ASC', (conversation_id,))
    for m in msgs:
        m['sources'] = json.loads(m['sources']) if m['sources'] else []
    return msgs


def delete_conversation(conversation_id: str) -> bool:
    return db.execute('DELETE FROM conversations WHERE id=?', (conversation_id,)) > 0
