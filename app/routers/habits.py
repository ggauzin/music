from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import Goal
from app.security import require_api_key
from app.services import habits

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_key)], tags=["habits"])


@router.get("/stats/summary")
async def summary(
    days: int = Query(7, ge=1, le=3650), calendar_days: bool = False, db: AsyncSession = Depends(get_db)
) -> dict:
    """Minutes, plays, skip rate, new artists, diversity, novelty, sessions, top artists/tracks/genres."""
    return await habits.summary(db, days, calendar_days=calendar_days)


@router.get("/stats/daily")
async def daily(days: int = Query(30, ge=1, le=730), db: AsyncSession = Depends(get_db)) -> list[dict]:
    return await habits.daily(db, days)


@router.get("/stats/heatmap")
async def heatmap(
    days: int = Query(90, ge=1, le=730), calendar_days: bool = False, db: AsyncSession = Depends(get_db)
) -> dict:
    return {"rows": "weekday (0=Monday)", "cols": "hour", "minutes": await habits.heatmap(db, days, calendar_days=calendar_days)}


@router.get("/stats/streaks")
async def streaks(min_minutes: float = 10, db: AsyncSession = Depends(get_db)) -> dict:
    return await habits.streaks(db, min_minutes)


@router.get("/stats/weekly-report")
async def weekly_report(db: AsyncSession = Depends(get_db)) -> dict:
    return {"text": await habits.weekly_report(db)}


class GoalIn(BaseModel):
    kind: str = Field(description=", ".join(habits.GOAL_KINDS))
    target: float = Field(gt=0)


@router.get("/goals/kinds")
async def goal_kinds() -> dict:
    return habits.GOAL_KINDS


@router.get("/goals")
async def goals(db: AsyncSession = Depends(get_db)) -> list[dict]:
    return await habits.goals_progress(db)


@router.post("/goals", status_code=201)
async def create_goal(body: GoalIn, db: AsyncSession = Depends(get_db)) -> dict:
    if body.kind not in habits.GOAL_KINDS:
        raise HTTPException(422, f"kind must be one of {list(habits.GOAL_KINDS)}")
    existing = (await db.execute(select(Goal).where(Goal.kind == body.kind, Goal.active.is_(True)))).scalar_one_or_none()
    if existing:
        existing.target = body.target
        goal = existing
    else:
        goal = Goal(kind=body.kind, target=body.target)
        db.add(goal)
    await db.commit()
    return {"id": goal.id, "kind": goal.kind, "target": goal.target}


@router.delete("/goals/{goal_id}", status_code=204)
async def delete_goal(goal_id: int, db: AsyncSession = Depends(get_db)) -> None:
    goal = await db.get(Goal, goal_id)
    if not goal:
        raise HTTPException(404)
    goal.active = False
    await db.commit()
