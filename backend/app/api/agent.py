import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.agent.memory import (
    conversation_belongs_to_user,
    create_conversation,
    ensure_memory_tables,
    load_history,
    save_message
)
from app.agent.service import run_agent
from app.database.connection import SessionLocal
from app.database.dependencies import get_current_user, get_db
from app.schemas.agent import AgentChatRequest


router = APIRouter(
    prefix="/api/agent",
    tags=["AI Agent"]
)

bearer_scheme = HTTPBearer()


@router.post("/chat")
async def chat_with_agent(
    request: AgentChatRequest,
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Send a message to the Twiggy Genie AI agent.
    Requires an authenticated user.

    Pass the returned conversation_id on the next request to continue
    the conversation using server-side history. If conversation_id is
    omitted, the request is handled statelessly using the supplied
    messages array.
    """

    try:
        if request.messages[-1].role != "user":
            raise HTTPException(
                status_code=422,
                detail="The last message must have role 'user'"
            )

        ensure_memory_tables(db)

        if request.conversation_id is None:
            conversation_id = create_conversation(db, user_id)
            run_history = request.messages
            new_messages = request.messages
        else:
            conversation_id = request.conversation_id

            if not conversation_belongs_to_user(db, user_id, conversation_id):
                raise HTTPException(
                    status_code=404,
                    detail="Conversation not found"
                )

            new_messages = [request.messages[-1]]
            run_history = (
                load_history(db, user_id, conversation_id)
                + new_messages
            )

        result = await run_agent(
            chat_history=run_history,
            access_token=credentials.credentials
        )

        for message in new_messages:
            save_message(
                db,
                user_id,
                conversation_id,
                message.role,
                message.content
            )

        save_message(
            db,
            user_id,
            conversation_id,
            "assistant",
            result["reply"]
        )

        db.commit()

        return {
            "user_id": user_id,
            "conversation_id": conversation_id,
            **result
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception as error:
        db.rollback()
        raise HTTPException(
            status_code=502,
            detail=f"Agent execution failed: {str(error)}"
        )


@router.post("/chat/stream")
async def chat_with_agent_stream(
    request: AgentChatRequest,
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Stream tool trace and reply chunks as Server-Sent Events."""

    try:
        if request.messages[-1].role != "user":
            raise HTTPException(
                status_code=422,
                detail="The last message must have role 'user'"
            )

        ensure_memory_tables(db)

        if request.conversation_id is None:
            conversation_id = create_conversation(db, user_id)
            run_history = request.messages
            new_messages = request.messages
        else:
            conversation_id = request.conversation_id

            if not conversation_belongs_to_user(db, user_id, conversation_id):
                raise HTTPException(
                    status_code=404,
                    detail="Conversation not found"
                )

            new_messages = [request.messages[-1]]
            run_history = (
                load_history(db, user_id, conversation_id)
                + new_messages
            )

        db.commit()

    except HTTPException:
        db.rollback()
        raise

    except Exception as error:
        db.rollback()
        raise HTTPException(
            status_code=502,
            detail=f"Agent execution failed: {str(error)}"
        )

    async def event_generator():
        try:
            result = await run_agent(
                chat_history=run_history,
                access_token=credentials.credentials
            )

            save_db = SessionLocal()
            try:
                ensure_memory_tables(save_db)

                for message in new_messages:
                    save_message(
                        save_db,
                        user_id,
                        conversation_id,
                        message.role,
                        message.content
                    )

                save_message(
                    save_db,
                    user_id,
                    conversation_id,
                    "assistant",
                    result["reply"]
                )
                save_db.commit()
            finally:
                save_db.close()

            for entry in result.get("tool_trace", []):
                event_name = (
                    "tool_call"
                    if entry.get("type") == "tool_call"
                    else "tool_result"
                )
                yield (
                    f"event: {event_name}\n"
                    f"data: {json.dumps(entry)}\n\n"
                )

            reply = result.get("reply", "")
            for index in range(0, len(reply), 48):
                chunk = reply[index:index + 48]
                yield (
                    "event: reply\n"
                    f"data: {json.dumps({'text': chunk})}\n\n"
                )
                await asyncio.sleep(0.01)

            done_payload = {
                "user_id": user_id,
                "conversation_id": conversation_id,
                "tools_available": result.get("tools_available", [])
            }
            yield (
                "event: done\n"
                f"data: {json.dumps(done_payload)}\n\n"
            )

        except Exception as error:
            yield (
                "event: error\n"
                f"data: {json.dumps({'detail': str(error)})}\n\n"
            )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no"
        }
    )
