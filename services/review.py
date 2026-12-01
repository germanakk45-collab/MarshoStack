from datetime import datetime, timedelta, timezone

DAYS = (1, 3, 7, 14)


def schedule(hours: int = 24, stage: int = 0, now: datetime | None = None) -> dict:
    return {"stage": stage, "due": ((now or datetime.now(timezone.utc)) + timedelta(hours=hours)).isoformat()}


def available(review: dict, now: datetime | None = None) -> bool:
    return datetime.fromisoformat(review["due"]) <= (now or datetime.now(timezone.utc))


def after_answer(previous: dict, correct: bool, now: datetime | None = None) -> dict:
    stage = min(previous["stage"] + 1, len(DAYS) - 1) if correct else 0
    return schedule(hours=DAYS[stage] * 24 if correct else 12, stage=stage, now=now)
