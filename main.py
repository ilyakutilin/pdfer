import shutil
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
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
                  file_size INTEGER,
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

    # Calculate totals
    total_pages = sum(f["page_count"] for f in files_data)
    total_size = sum(f["file_size"] for f in files_data)
    file_count = len(files_data)

    conn.close()

    return templates.TemplateResponse(
        "request_detail.html",
        {
            "request": request,
            "req": req_data,
            "files": files_data,
            "file_count": file_count,
            "total_pages": total_pages,
            "total_size": total_size,
        },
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
        (request_id, datetime.now(), "uploaded"),
    )

    # Process each file
    for file in files:
        # Save file
        file_path = request_dir / file.filename
        with open(file_path, "wb") as f:
            shutil.copyfileobj(file.file, f)

        # Get file size
        file_size = file_path.stat().st_size

        # Count pages
        try:
            pdf_reader = PdfReader(file_path)
            page_count = len(pdf_reader.pages)
        except Exception:
            page_count = 0

        # Save file metadata
        c.execute(
            """INSERT INTO files (request_id, filename, page_count, file_size, file_path)
                     VALUES (?, ?, ?, ?, ?)""",
            (request_id, file.filename, page_count, file_size, str(file_path)),
        )

    conn.commit()
    conn.close()

    return {"request_id": request_id}


@app.post("/request/{request_id}/process")
async def process_request(request_id: str, operations: list[str] = Form(...)):
    """
    Process PDFs with selected operations
    """
    conn = get_db()
    c = conn.cursor()

    # Check if request exists
    c.execute("SELECT * FROM requests WHERE id = ?", (request_id,))
    req = c.fetchone()
    if not req:
        conn.close()
        raise HTTPException(status_code=404, detail="Request not found")

    # Get all files for this request
    c.execute("SELECT * FROM files WHERE request_id = ?", (request_id,))
    files = c.fetchall()

    # Update status
    c.execute("UPDATE requests SET status = ? WHERE id = ?", ("processing", request_id))
    conn.commit()
    conn.close()

    # Process operations
    for operation in operations:
        if operation == "ocr":
            await perform_ocr(request_id, files)
        elif operation == "rotate_ocr":
            await perform_rotate_based_on_ocr(request_id, files)

    # Update status to completed
    conn = get_db()
    c = conn.cursor()
    c.execute("UPDATE requests SET status = ? WHERE id = ?", ("completed", request_id))
    conn.commit()
    conn.close()

    return JSONResponse({"status": "success", "message": "Processing completed"})


async def perform_ocr(request_id: str, files: list):
    """
    Perform OCR on all PDF files
    TODO: Implement OCR functionality
    """
    pass


async def perform_rotate_based_on_ocr(request_id: str, files: list):
    """
    Rotate pages based on OCR text detection
    TODO: Implement rotation based on OCR
    """
    pass


def format_file_size(size_bytes: int) -> str:
    """Convert bytes to human-readable format"""
    for unit in ["B", "KB", "MB", "GB"]:
        if size_bytes < 1024.0:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.1f} TB"


# Make format_file_size available in templates
templates.env.globals["format_size"] = format_file_size

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
