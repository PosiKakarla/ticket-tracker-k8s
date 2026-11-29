import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import psycopg
import redis
from fastapi import FastAPI, HTTPException
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

# ---------- 1. Connections ----------
CACHE_KEY = "tickets:all"
cache = redis.Redis(host=os.getenv("REDIS_HOST", "redis"), decode_responses=True,
                    socket_timeout=2, socket_connect_timeout=2)


def db():
    return psycopg.connect(
        host=os.getenv("DB_HOST", "postgres"),
        dbname=os.getenv("DB_NAME", "tickets"),
        user=os.getenv("DB_USER", "tickets"),
        password=os.environ["DB_PASSWORD"],
        connect_timeout=3,
        row_factory=dict_row,
    )


# ---------- 2. Startup: create the table ----------
@asynccontextmanager
async def lifespan(app: FastAPI):
    with db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS tickets (
            id SERIAL PRIMARY KEY,
            title TEXT NOT NULL,
            sla_hours INT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
    yield


app = FastAPI(title="Ticket Tracker", lifespan=lifespan)


class Ticket(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    sla_hours: int = Field(gt=0, le=720)


# ---------- 3. Health checks ----------
@app.get("/api/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/api/readyz")
def readyz():
    try:
        with db() as conn:
            conn.execute("SELECT 1")
    except psycopg.Error:
        raise HTTPException(503, "database unavailable")
    return {"status": "ready"}


# ---------- 4. Tickets ----------
@app.get("/api/tickets")
def list_tickets():
    rows = None
    try:
        hit = cache.get(CACHE_KEY)
        if hit:
            rows = json.loads(hit)
    except redis.RedisError:
        pass
    if rows is None:
        with db() as conn:
            rows = conn.execute("""SELECT id, title, sla_hours,
                created_at + make_interval(hours => sla_hours) AS due_at
                FROM tickets ORDER BY id""").fetchall()
        for r in rows:
            r["due_at"] = r["due_at"].isoformat()
        try:
            cache.setex(CACHE_KEY, 30, json.dumps(rows))
        except redis.RedisError:
            pass
    now = datetime.now(timezone.utc)
    for r in rows:
        r["breached"] = now > datetime.fromisoformat(r["due_at"])
    return rows


@app.post("/api/tickets", status_code=201)
def create_ticket(ticket: Ticket):
    with db() as conn:
        row = conn.execute(
            "INSERT INTO tickets (title, sla_hours) VALUES (%s, %s) RETURNING id",
            (ticket.title, ticket.sla_hours)).fetchone()
    try:
        cache.delete(CACHE_KEY)
    except redis.RedisError:
        pass
    return row# cache test
# cache test 2
