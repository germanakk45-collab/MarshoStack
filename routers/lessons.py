from uuid import UUID

from fastapi import APIRouter, Request

from schemas import Action, StartLesson
from services import demo

router = APIRouter(prefix="/api")


@router.get("/status")
def status(request: Request):
    return {"live_available": request.app.state.learning.tutor.available, "demo_goal": demo.GOAL}


@router.get("/lessons")
def list_lessons(request: Request):
    return request.app.state.learning.list()


@router.post("/lessons", status_code=201)
async def start_lesson(data: StartLesson, request: Request):
    return await request.app.state.learning.start(data)


@router.get("/lessons/{lesson_id}")
def get_lesson(lesson_id: UUID, request: Request):
    return request.app.state.learning.get(str(lesson_id))


@router.post("/lessons/{lesson_id}/actions")
async def lesson_action(lesson_id: UUID, action: Action, request: Request):
    return await request.app.state.learning.action(str(lesson_id), action)
