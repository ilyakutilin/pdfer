import asyncio
import io
import logging
import shutil
import sqlite3
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import ocrmypdf
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from pypdf import PdfReader

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI()
templates = Jinja2Templates(directory="templates")

# Configuration
UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(exist_ok=True)
DB_PATH = "pdf_service.db"
EXECUTOR = ThreadPoolExecutor(max_workers=2)  # Limit concurrent PDF processing


# Initialize database
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS requests
                 (id TEXT PRIMARY KEY, 
                  created_at TIMESTAMP,
                  status TEXT,
                  operations TEXT,
                  files_total INTEGER DEFAULT 0,
                  files_processed INTEGER DEFAULT 0,
                  current_file TEXT,
                  eta_seconds INTEGER DEFAULT 0)""")
    c.execute("""CREATE TABLE IF NOT EXISTS files
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  request_id TEXT,
                  filename TEXT,
                  page_count INTEGER,
                  file_size INTEGER,
                  file_path TEXT,
                  output_path TEXT,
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


@app.get("/request/{request_id}/progress")
async def get_progress(request_id: str):
    """Get current processing progress"""
    conn = get_db()
    c = conn.cursor()
    c.execute(
        "SELECT status, files_total, files_processed, current_file, eta_seconds FROM requests WHERE id = ?",
        (request_id,),
    )
    req = c.fetchone()
    conn.close()

    if not req:
        raise HTTPException(status_code=404, detail="Request not found")

    if req["files_total"] > 0:
        progress_percent = int((req["files_processed"] / req["files_total"]) * 100)
    else:
        progress_percent = 0

    return JSONResponse(
        {
            "status": req["status"],
            "progress": progress_percent,
            "files_processed": req["files_processed"],
            "files_total": req["files_total"],
            "current_file": req["current_file"],
            "eta_seconds": req["eta_seconds"],
        }
    )


@app.get("/request/{request_id}/download")
async def download_processed_files(request_id: str):
    """Download processed files as ZIP"""
    conn = get_db()
    c = conn.cursor()

    c.execute("SELECT * FROM requests WHERE id = ?", (request_id,))
    req = c.fetchone()
    if not req:
        conn.close()
        raise HTTPException(status_code=404, detail="Request not found")

    c.execute(
        "SELECT output_path, filename FROM files WHERE request_id = ?", (request_id,)
    )
    files = c.fetchall()
    conn.close()

    if not files:
        raise HTTPException(status_code=404, detail="No files found")

    # Create ZIP file in memory
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for file in files:
            output_path = Path(file["output_path"])
            if output_path.exists():
                zip_file.write(output_path, arcname=file["filename"])

    zip_buffer.seek(0)

    return StreamingResponse(
        iter([zip_buffer.getvalue()]),
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename=processed_{request_id}.zip"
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
        except Exception as e:
            logger.error(f"Error reading PDF {file.filename}: {e}")
            page_count = 0

        # Define output path
        output_path = request_dir / f"processed_{file.filename}"

        # Save file metadata
        c.execute(
            """INSERT INTO files (request_id, filename, page_count, file_size, file_path, output_path)
                     VALUES (?, ?, ?, ?, ?, ?)""",
            (
                request_id,
                file.filename,
                page_count,
                file_size,
                str(file_path),
                str(output_path),
            ),
        )

    conn.commit()
    conn.close()

    return {"request_id": request_id}


@app.post("/request/{request_id}/process")
async def process_request(request_id: str, operations: list[str] = Form(...)):
    """
    Start PDF processing with selected operations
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

    # Store operations and initialize progress
    operations_str = ",".join(operations)
    c.execute(
        """UPDATE requests 
                 SET status = ?, operations = ?, files_total = ?, files_processed = ?
                 WHERE id = ?""",
        ("processing", operations_str, len(files), 0, request_id),
    )
    conn.commit()
    conn.close()

    # Start processing in background
    asyncio.create_task(process_pdfs_background(request_id, list(files), operations))

    return JSONResponse({"status": "processing_started"})


async def process_pdfs_background(request_id: str, files: list, operations: list):
    """
    Background task to process PDFs
    """
    import time

    start_time = time.time()

    try:
        do_ocr = "ocr" in operations
        do_rotation = "rotate" in operations

        for idx, file in enumerate(files):
            # Update current file and progress
            conn = get_db()
            c = conn.cursor()
            c.execute(
                """UPDATE requests 
                         SET files_processed = ?, current_file = ?
                         WHERE id = ?""",
                (idx, file["filename"], request_id),
            )
            conn.commit()
            conn.close()

            # Process PDF
            try:
                await process_single_pdf(
                    file["file_path"], file["output_path"], do_ocr, do_rotation
                )
            except Exception as e:
                logger.error(f"Error processing {file['filename']}: {e}")

            # Calculate ETA
            elapsed = time.time() - start_time
            if idx > 0:
                avg_time_per_file = elapsed / (idx + 1)
                remaining_files = len(files) - (idx + 1)
                eta_seconds = int(avg_time_per_file * remaining_files)
            else:
                eta_seconds = 0

            conn = get_db()
            c = conn.cursor()
            c.execute(
                """UPDATE requests 
                         SET eta_seconds = ?
                         WHERE id = ?""",
                (eta_seconds, request_id),
            )
            conn.commit()
            conn.close()

        # Mark as completed
        conn = get_db()
        c = conn.cursor()
        c.execute(
            """UPDATE requests 
                     SET status = ?, files_processed = ?, current_file = NULL
                     WHERE id = ?""",
            ("completed", len(files), request_id),
        )
        conn.commit()
        conn.close()

        logger.info(f"Request {request_id} processing completed")

    except Exception as e:
        logger.error(f"Background processing failed for request {request_id}: {e}")
        conn = get_db()
        c = conn.cursor()
        c.execute("UPDATE requests SET status = ? WHERE id = ?", ("error", request_id))
        conn.commit()
        conn.close()


async def process_single_pdf(
    input_path: str, output_path: str, do_ocr: bool, do_rotation: bool
):
    """
    Process a single PDF with OCR and/or rotation
    """
    loop = asyncio.get_event_loop()

    def ocr_task():
        try:
            logger.info(f"Processing {input_path}: OCR={do_ocr}, Rotate={do_rotation}")

            # ocrmypdf will add OCR layer by default
            # skip_text=True skips adding OCR layer (but still does rotation if enabled)
            result = ocrmypdf.ocr(
                input_path,
                output_path,
                language="eng+rus",
                rotate_pages=do_rotation,
                skip_text=not do_ocr,  # False = add OCR layer, True = skip OCR layer
                force_ocr=do_ocr,  # Force OCR even if text exists
                verbose=1,
            )

            logger.info(f"OCR result for {input_path}: {result}")

            if result != ocrmypdf.ExitCode.ok:
                logger.warning(
                    f"OCR processing returned code {result} for {input_path}"
                )
                if not Path(output_path).exists():
                    logger.info("Output file doesn't exist, copying input to output")
                    shutil.copy(input_path, output_path)
        except Exception as e:
            logger.error(f"OCR failed for {input_path}: {e}", exc_info=True)
            # If OCR fails, copy original file
            if not Path(output_path).exists():
                shutil.copy(input_path, output_path)

    await loop.run_in_executor(EXECUTOR, ocr_task)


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
