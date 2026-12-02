from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import PlainTextResponse

from schemas import Action, ProviderSettings, RenameChat, StartLesson
from services import courses, demo
from services.learning import Learning, LearningError
from services.notes import markdown, transcript_markdown

router = APIRouter(prefix="/api")


@router.get("/courses")
def catalog():
    return courses.catalog()


@router.get("/status")
def status(request: Request):
    return {"live_available": request.app.state.learning.tutor.available, "demo_goal": demo.GOAL}


@router.get("/lessons")
def list_lessons(request: Request, q: str = Query(default="", max_length=180)):
    return request.app.state.learning.list(q)


@router.get("/settings")
def settings(request: Request):
    return request.app.state.learning.tutor.metadata()


@router.put("/settings")
async def update_settings(request: Request):
    # Не возвращаем введённый секрет даже при ошибке валидации.
    try:
        data = ProviderSettings.model_validate(await request.json())
    except ValueError:
        raise LearningError("Проверьте адрес, имя модели и длину ключа.", 422) from None
    learning = request.app.state.learning
    tutor = learning.tutor.configured(data)
    request.app.state.learning = Learning(learning.db, tutor)
    return tutor.metadata()


@router.post("/lessons", status_code=201)
async def start_lesson(data: StartLesson, request: Request):
    return await request.app.state.learning.start(data)


@router.get("/lessons/{lesson_id}")
def get_lesson(lesson_id: UUID, request: Request):
    return request.app.state.learning.get(str(lesson_id))


@router.patch("/lessons/{lesson_id}")
def rename_chat(lesson_id: UUID, data: RenameChat, request: Request):
    return request.app.state.learning.rename(str(lesson_id), data.title)


@router.delete("/lessons/{lesson_id}", status_code=204)
def delete_chat(lesson_id: UUID, request: Request):
    request.app.state.learning.delete(str(lesson_id))
    return Response(status_code=204)


@router.get("/lessons/{lesson_id}/notes.md")
def download_notes(lesson_id: UUID, request: Request):
    lesson = request.app.state.learning.get(str(lesson_id))
    if not any(topic["material"] for topic in lesson["topics"]):
        raise LearningError("Конспект появится после освоения темы.", 404)
    return PlainTextResponse(markdown(lesson), media_type="text/markdown",
                             headers={"Content-Disposition": 'attachment; filename="marshostack-notes.md"'})


@router.get("/lessons/{lesson_id}/chat.md")
def download_chat(lesson_id: UUID, request: Request):
    lesson = request.app.state.learning.get(str(lesson_id))
    return PlainTextResponse(transcript_markdown(lesson), media_type="text/markdown",
                              headers={"Content-Disposition": 'attachment; filename="marshostack-chat.md"'})


@router.get("/lessons/{lesson_id}/notebook.md")
def download_notebook(lesson_id: UUID, request: Request):
    lesson = request.app.state.learning.get(str(lesson_id))
    from services.notes import notebook_markdown
    return PlainTextResponse(notebook_markdown(lesson), media_type="text/markdown",
                             headers={"Content-Disposition": 'attachment; filename="marshostack-notebook.md"'})


@router.post("/lessons/{lesson_id}/actions")
async def lesson_action(lesson_id: UUID, action: Action, request: Request):
    return await request.app.state.learning.action(str(lesson_id), action)
