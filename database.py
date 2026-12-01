from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import URL, create_engine, event, select, update
from sqlalchemy.orm import Session

from models import Base, Lesson, Turn


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.engine = create_engine(URL.create("sqlite", database=str(path)))

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        Base.metadata.create_all(self.engine)
        with self.write() as session:
            session.execute(update(Turn).where(Turn.status == "running").values(status="failed"))
            for lesson in session.scalars(select(Lesson).where(Lesson.active_request.is_not(None))):
                lesson.active_request = None

    @contextmanager
    def write(self) -> Iterator[Session]:
        # Блокируем только короткое чтение/изменение SQLite, не вызов модели.
        with Session(self.engine) as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            yield session
            session.commit()
