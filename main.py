import shutil
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pypdf import PdfReader

app = FastAPI()
templates = Jinja2Templates(directory="templates")

# Configuration
UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(exist_ok=True)
DB_PATH = "pdf_service.db"


# Initialize database
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS requests
                 (id TEXT PRIMARY KEY, 
                  created_at TIMESTAMP,
                  status TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS files
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  request_id TEXT,
                  filename TEXT,
                  page_count INTEGER,
                  file_path TEXT,
                  FOREIGN KEY(request_id) REFERENCES requests(id))""")
    conn.commit()
    conn.close()


init_db()


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse("upload.html", {"request": request})


@app.get("/requests", response_class=HTMLResponse)
async def list_requests(request: Request):
    conn = get_db()
    c = conn.cursor()
    c.execute("""SELECT r.id, r.created_at, r.status, COUNT(f.id) as file_count
                 FROM requests r
                 LEFT JOIN files f ON r.id = f.request_id
                 GROUP BY r.id
                 ORDER BY r.created_at DESC""")
    requests_data = c.fetchall()
    conn.close()
    return templates.TemplateResponse(
        "requests.html", {"request": request, "requests": requests_data}
    )


@app.get("/request/{request_id}", response_class=HTMLResponse)
async def view_request(request: Request, request_id: str):
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT * FROM requests WHERE id = ?", (request_id,))
    req_data = c.fetchone()

    if not req_data:
        conn.close()
        raise HTTPException(status_code=404, detail="Request not found")

    c.execute("SELECT * FROM files WHERE request_id = ?", (request_id,))
    files_data = c.fetchall()
    conn.close()

    return templates.TemplateResponse(
        "request_detail.html",
        {"request": request, "req": req_data, "files": files_data},
    )


@app.post("/upload")
async def upload_files(files: list[UploadFile] = File(...)):
    # Generate unique request ID
    request_id = str(uuid.uuid4())[:8]

    # Create request directory
    request_dir = UPLOAD_DIR / request_id
    request_dir.mkdir(exist_ok=True)

    # Save request to database
    conn = get_db()
    c = conn.cursor()
    c.execute(
        "INSERT INTO requests (id, created_at, status) VALUES (?, ?, ?)",
        (request_id, datetime.now(), "completed"),
    )

    # Process each file
    for file in files:
        # Save file
        file_path = request_dir / file.filename
        with open(file_path, "wb") as f:
            shutil.copyfileobj(file.file, f)

        # Count pages
        try:
            pdf_reader = PdfReader(file_path)
            page_count = len(pdf_reader.pages)
        except Exception:
            page_count = 0

        # Save file metadata
        c.execute(
            """INSERT INTO files (request_id, filename, page_count, file_path)
                     VALUES (?, ?, ?, ?)""",
            (request_id, file.filename, page_count, str(file_path)),
        )

    conn.commit()
    conn.close()

    return {"request_id": request_id}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
