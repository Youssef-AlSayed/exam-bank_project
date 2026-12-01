import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "exam.db"

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS majors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS academic_years (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    major_id INTEGER NOT NULL REFERENCES majors(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    UNIQUE (major_id, name)
);
CREATE TABLE IF NOT EXISTS subjects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    year_id INTEGER NOT NULL REFERENCES academic_years(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    UNIQUE (year_id, name)
);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    type TEXT NOT NULL CHECK (type IN ('MCQ', 'TF')),
    question_text TEXT NOT NULL,
    options TEXT NOT NULL,              -- JSON array of strings
    correct_index INTEGER NOT NULL,     -- index into options
    explanation TEXT,
    answer_inferred INTEGER NOT NULL DEFAULT 0,  -- 1 if AI guessed (unmarked in PDF)
    source_pdf TEXT,
    UNIQUE (subject_id, question_text)
);
"""


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with get_conn() as conn:
        conn.executescript(SCHEMA)