import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.agent import run_agent
from app.database import get_db, init_db
from app import tools

load_dotenv()

TEMPLATES_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="WhatsApp AI Assistant", lifespan=lifespan)


def _twiml_response(message: str) -> Response:
    escaped = (
        message.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    body = f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{escaped}</Message></Response>'
    return Response(content=body, media_type="application/xml")


@app.post("/webhook")
async def twilio_webhook(
    Body: str = Form(""),
    From: str = Form(""),
    db: Session = Depends(get_db),
):
    message = Body.strip()
    if not message:
        return _twiml_response("I didn't receive a message. Please try again.")

    use_agent = os.getenv("GOOGLE_API_KEY")
    if use_agent:
        try:
            reply = run_agent(message, db)
        except Exception as e:
            reply = f"Sorry, something went wrong processing your message. ({type(e).__name__})"
    else:
        reply = f"Echo: {message}"

    return _twiml_response(reply)


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, db: Session = Depends(get_db)):
    task_list = tools.get_all_tasks(db)
    event_list = tools.get_upcoming_events(db)
    note_list = tools.get_all_notes(db)
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "tasks": task_list,
            "events": event_list,
            "notes": note_list,
        },
    )


@app.get("/api/tasks")
async def api_tasks(db: Session = Depends(get_db)):
    return JSONResponse([tools.task_to_dict(t) for t in tools.get_all_tasks(db)])


@app.get("/api/events")
async def api_events(db: Session = Depends(get_db)):
    return JSONResponse([tools.event_to_dict(e) for e in tools.get_upcoming_events(db)])


@app.get("/api/notes")
async def api_notes(db: Session = Depends(get_db)):
    return JSONResponse([tools.note_to_dict(n) for n in tools.get_all_notes(db)])


@app.post("/api/tasks/{task_id}/complete")
async def api_complete_task(task_id: int, db: Session = Depends(get_db)):
    task = tools.complete_task(db, task_id)
    if not task:
        return JSONResponse({"error": "Task not found"}, status_code=404)
    return JSONResponse(tools.task_to_dict(task))


@app.get("/health")
async def health():
    return {"status": "ok"}
