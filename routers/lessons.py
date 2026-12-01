from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

from schemas import Action, StartLesson
from services import demo
from services.learning import LearningError
from services.notes import markdown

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


@router.get("/lessons/{lesson_id}/notes.md")
def download_notes(lesson_id: UUID, request: Request):
    lesson = request.app.state.learning.get(str(lesson_id))
    if not any(topic["material"] for topic in lesson["topics"]):
        raise LearningError("Конспект появится после освоения темы.", 404)
    return PlainTextResponse(markdown(lesson), media_type="text/markdown",
                             headers={"Content-Disposition": 'attachment; filename="marshostack-notes.md"'})


@router.post("/lessons/{lesson_id}/actions")
async def lesson_action(lesson_id: UUID, action: Action, request: Request):
    return await request.app.state.learning.action(str(lesson_id), action)
