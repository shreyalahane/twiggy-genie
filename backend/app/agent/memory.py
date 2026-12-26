from uuid import uuid4

from sqlalchemy import text

from app.schemas.agent import ChatMessage


_schema_ready = False


def ensure_memory_tables(db):
    """Create the agent conversation tables once if they do not exist."""

    global _schema_ready

    if _schema_ready:
        return

    db.execute(
        text("""
            CREATE TABLE IF NOT EXISTS agent_conversations (
                conversation_id CHAR(36) PRIMARY KEY,
                user_id BIGINT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    ON UPDATE CURRENT_TIMESTAMP,
                INDEX idx_agent_conversations_user (user_id)
            )
        """)
    )

    db.execute(
        text("""
            CREATE TABLE IF NOT EXISTS agent_messages (
                message_id BIGINT AUTO_INCREMENT PRIMARY KEY,
                conversation_id CHAR(36) NOT NULL,
                user_id BIGINT NOT NULL,
                role ENUM('user', 'assistant') NOT NULL,
                content MEDIUMTEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_agent_messages_conv (conversation_id, user_id, message_id)
            )
        """)
    )

    db.commit()
    _schema_ready = True


def create_conversation(db, user_id: int) -> str:
    conversation_id = str(uuid4())

    db.execute(
        text("""
            INSERT INTO agent_conversations (conversation_id, user_id)
            VALUES (:conversation_id, :user_id)
        """),
        {"conversation_id": conversation_id, "user_id": user_id}
    )

    return conversation_id


def conversation_belongs_to_user(db, user_id: int, conversation_id: str) -> bool:
    row = db.execute(
        text("""
            SELECT 1
            FROM agent_conversations
            WHERE conversation_id = :conversation_id
              AND user_id = :user_id
        """),
        {"conversation_id": conversation_id, "user_id": user_id}
    ).first()

    return row is not None


def load_history(db, user_id: int, conversation_id: str) -> list[ChatMessage]:
    rows = db.execute(
        text("""
            SELECT role, content
            FROM agent_messages
            WHERE conversation_id = :conversation_id
              AND user_id = :user_id
            ORDER BY message_id ASC
        """),
        {"conversation_id": conversation_id, "user_id": user_id}
    ).mappings().all()

    return [
        ChatMessage(role=row["role"], content=row["content"])
        for row in rows
    ]


def save_message(db, user_id: int, conversation_id: str, role: str, content: str):
    db.execute(
        text("""
            INSERT INTO agent_messages
                (conversation_id, user_id, role, content)
            VALUES
                (:conversation_id, :user_id, :role, :content)
        """),
        {
            "conversation_id": conversation_id,
            "user_id": user_id,
            "role": role,
            "content": content
        }
    )
