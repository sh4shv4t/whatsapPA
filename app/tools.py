from datetime import date, datetime

from sqlalchemy.orm import Session

from app.models import Event, Note, Task


def save_task(
    db: Session,
    title: str,
    due_date: str | None = None,
    priority: str = "medium",
) -> Task:
    task = Task(title=title, due_date=due_date, priority=priority)
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


def save_note(db: Session, content: str) -> Note:
    note = Note(content=content)
    db.add(note)
    db.commit()
    db.refresh(note)
    return note


def save_event(
    db: Session,
    title: str,
    event_date: str | None = None,
    event_time: str | None = None,
    duration: str | None = None,
    location: str | None = None,
) -> Event:
    event = Event(
        title=title,
        event_date=event_date,
        event_time=event_time,
        duration=duration,
        location=location,
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


def query_tasks(db: Session, for_today: bool = False) -> list[Task]:
    query = db.query(Task).filter(Task.status == "pending")
    if for_today:
        today = date.today().isoformat()
        query = query.filter(Task.due_date == today)
    return query.order_by(Task.created_at.desc()).all()


def get_all_tasks(db: Session) -> list[Task]:
    return (
        db.query(Task)
        .filter(Task.status == "pending")
        .order_by(Task.created_at.desc())
        .all()
    )


def get_upcoming_events(db: Session) -> list[Event]:
    return db.query(Event).order_by(Event.created_at.desc()).all()


def get_all_notes(db: Session) -> list[Note]:
    return db.query(Note).order_by(Note.created_at.desc()).all()


def complete_task(db: Session, task_id: int) -> Task | None:
    task = db.query(Task).filter(Task.id == task_id).first()
    if task:
        task.status = "completed"
        db.commit()
        db.refresh(task)
    return task


def task_to_dict(task: Task) -> dict:
    return {
        "id": task.id,
        "title": task.title,
        "due_date": task.due_date,
        "priority": task.priority,
        "status": task.status,
        "created_at": task.created_at.isoformat() if task.created_at else None,
    }


def event_to_dict(event: Event) -> dict:
    return {
        "id": event.id,
        "title": event.title,
        "event_date": event.event_date,
        "event_time": event.event_time,
        "duration": event.duration,
        "location": event.location,
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }


def note_to_dict(note: Note) -> dict:
    return {
        "id": note.id,
        "content": note.content,
        "created_at": note.created_at.isoformat() if note.created_at else None,
    }
