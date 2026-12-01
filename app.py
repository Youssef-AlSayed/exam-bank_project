import json

from flask import Flask, jsonify, render_template, request

from db import get_conn, init_db

app = Flask(__name__)
init_db()

EXAM_SIZE = 10


@app.get("/")
def index():
    """Home: Major -> Year -> Subject picker. Tree is embedded for instant cascading."""
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT m.id AS mid, m.name AS major, y.id AS yid, y.name AS year,
                   s.id AS sid, s.name AS subject,
                   (SELECT COUNT(*) FROM questions q WHERE q.subject_id = s.id) AS n
            FROM majors m
            LEFT JOIN academic_years y ON y.major_id = m.id
            LEFT JOIN subjects s ON s.year_id = y.id
            ORDER BY m.name, y.name, s.name""").fetchall()
    tree = {}
    for r in rows:
        major = tree.setdefault(r["mid"], {"name": r["major"], "years": {}})
        if r["yid"]:
            year = major["years"].setdefault(
                r["yid"], {"name": r["year"], "subjects": []})
            if r["sid"]:
                year["subjects"].append(
                    {"id": r["sid"], "name": r["subject"], "count": r["n"]})
    return render_template("index.html", tree=tree, exam_size=EXAM_SIZE)


@app.get("/exam/<int:subject_id>")
def exam(subject_id):
    with get_conn() as conn:
        row = conn.execute("""
            SELECT s.id, s.name AS subject, y.name AS year, m.name AS major,
                   (SELECT COUNT(*) FROM questions WHERE subject_id = s.id) AS n
            FROM subjects s
            JOIN academic_years y ON y.id = s.year_id
            JOIN majors m ON m.id = y.major_id
            WHERE s.id = ?""", (subject_id,)).fetchone()
    if row is None:
        return render_template("quiz.html", ctx=None, error="not_found"), 404
    return render_template(
        "quiz.html", ctx=dict(row), exam_size=min(EXAM_SIZE, row["n"]),
        error="empty" if row["n"] == 0 else None)


@app.get("/api/exam/<int:subject_id>")
def api_exam(subject_id):
    """Random questions (EXAM_SIZE of them). Answers are included so grading is instant
    (fine for practice; move grading server-side if this ever becomes a real test)."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM questions WHERE subject_id = ? ORDER BY RANDOM() LIMIT ?",
            (subject_id, EXAM_SIZE)).fetchall()
    return jsonify([{
        "id": r["id"], "type": r["type"], "text": r["question_text"],
        "options": json.loads(r["options"]), "correct": r["correct_index"],
        "explanation": r["explanation"] or "",
        "inferred": bool(r["answer_inferred"]),
    } for r in rows])


if __name__ == "__main__":
    app.run(debug=True)