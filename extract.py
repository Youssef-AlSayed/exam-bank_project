"""Extract MCQ/TF questions from exam PDFs into exam.db.

Usage:
  python extract.py pdfs/networks_2023.pdf --major "Computer Science" \
      --year "Year 3" --subject "Computer Networks"
  python extract.py pdfs/ --major ... --year ... --subject ...   # whole folder
"""
import argparse
import io
import json
import os
import sys
import time
from pathlib import Path
from typing import Literal

import pymupdf
from dotenv import load_dotenv
from google import genai
from google.genai import types
from PIL import Image, ImageEnhance, ImageOps
from pydantic import BaseModel

from db import get_conn, init_db

load_dotenv()

MODELS = [m.strip() for m in os.getenv(
    "GEMINI_MODELS", "gemini-3.8-flash,gemini-2.5-flash").split(",") if m.strip()]
RETRIES_PER_MODEL = 3

PROMPT = """You are reading pages from a university exam paper.
Extract ONLY multiple-choice (MCQ) and True/False (TF) questions. Ignore essay,
short-answer, fill-in-the-blank and any other question types.

Rules:
- Keep the original language of every question and option (Arabic stays Arabic).
- Remove numbering/letters like "1." or "a)" from question_text and options.
- TF questions: options must be ["True", "False"] (or ["صح", "خطأ"] for Arabic exams).
- correct_index is the 0-based index of the right option.
- If the paper marks the answer (circle, tick, bold, key), use it and set
  answer_marked=true. If unmarked, work out the most likely correct answer
  yourself and set answer_marked=false.
- explanation: one or two sentences on why the answer is correct, in the
  question's language.
- If a question is cut off at the page edge and incomplete, skip it.
- If the pages contain no MCQ/TF questions, return an empty list."""


class Question(BaseModel):
    type: Literal["MCQ", "TF"]
    question_text: str
    options: list[str]
    correct_index: int
    answer_marked: bool
    explanation: str


def render_pages(pdf_path: Path, dpi: int = 200):
    """Yield (page_number, PNG bytes) with grayscale + boosted contrast."""
    doc = pymupdf.open(pdf_path)
    for i, page in enumerate(doc, start=1):
        pix = page.get_pixmap(dpi=dpi)
        img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("L")
        img = ImageOps.autocontrast(img, cutoff=1)
        img = ImageEnhance.Contrast(img).enhance(1.4)
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        yield i, buf.getvalue()


def call_gemini(client, images: list[bytes]) -> list[Question]:
    """Try each model in order, retrying with exponential backoff."""
    parts = [types.Part.from_bytes(data=b, mime_type="image/png") for b in images]
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=list[Question],
        temperature=0.1,
    )
    last_err = None
    for model in MODELS:
        for attempt in range(RETRIES_PER_MODEL):
            try:
                resp = client.models.generate_content(
                    model=model, contents=[*parts, PROMPT], config=config)
                return [Question(**q) for q in json.loads(resp.text)]
            except Exception as e:  # network, 429, 5xx, bad JSON...
                last_err = e
                wait = 2 ** attempt * 2
                print(f"    {model} attempt {attempt + 1} failed: {e!s:.120} "
                      f"(retry in {wait}s)")
                time.sleep(wait)
        print(f"    switching away from {model}")
    raise RuntimeError(f"All models failed: {last_err}")


def get_or_create(conn, table, lookup: dict, extra_cols=()):
    cols, vals = zip(*lookup.items())
    where = " AND ".join(f"{c} = ?" for c in cols)
    row = conn.execute(f"SELECT id FROM {table} WHERE {where}", vals).fetchone()
    if row:
        return row["id"]
    marks = ",".join("?" * len(cols))
    cur = conn.execute(
        f"INSERT INTO {table} ({','.join(cols)}) VALUES ({marks})", vals)
    return cur.lastrowid


def valid(q: Question) -> bool:
    n = len(q.options)
    if q.type == "TF" and n != 2:
        return False
    if q.type == "MCQ" and not 2 <= n <= 6:
        return False
    return 0 <= q.correct_index < n and bool(q.question_text.strip())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path", help="PDF file or folder of PDFs")
    ap.add_argument("--major", required=True)
    ap.add_argument("--year", required=True)
    ap.add_argument("--subject", required=True)
    ap.add_argument("--pages-per-call", type=int, default=2)
    args = ap.parse_args()

    if not os.getenv("GEMINI_API_KEY"):
        sys.exit("GEMINI_API_KEY missing. Add it to your .env file.")
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

    p = Path(args.path)
    pdfs = sorted(p.glob("*.pdf")) if p.is_dir() else [p]
    if not pdfs:
        sys.exit("No PDFs found.")

    init_db()
    conn = get_conn()
    major_id = get_or_create(conn, "majors", {"name": args.major})
    year_id = get_or_create(
        conn, "academic_years", {"major_id": major_id, "name": args.year})
    subject_id = get_or_create(
        conn, "subjects", {"year_id": year_id, "name": args.subject})
    conn.commit()

    total_new = 0
    for pdf in pdfs:
        print(f"\n{pdf.name}")
        pages = list(render_pages(pdf))
        for i in range(0, len(pages), args.pages_per_call):
            chunk = pages[i:i + args.pages_per_call]
            label = f"{chunk[0][0]}-{chunk[-1][0]}"
            print(f"  pages {label}...")
            try:
                questions = call_gemini(client, [b for _, b in chunk])
            except RuntimeError as e:
                print(f"  SKIPPED pages {label}: {e}")
                continue
            for q in questions:
                if not valid(q):
                    print(f"    dropped malformed: {q.question_text[:50]!r}")
                    continue
                cur = conn.execute(
                    """INSERT OR IGNORE INTO questions
                       (subject_id, type, question_text, options, correct_index,
                        explanation, answer_inferred, source_pdf)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (subject_id, q.type, q.question_text.strip(),
                     json.dumps(q.options, ensure_ascii=False), q.correct_index,
                     q.explanation, 0 if q.answer_marked else 1, pdf.name))
                total_new += cur.rowcount
            conn.commit()
    print(f"\nDone. {total_new} new questions added to '{args.subject}'.")
    print("Tip: questions with answer_inferred=1 were AI-guessed; spot-check them.")


if __name__ == "__main__":
    main()