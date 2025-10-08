# PDF Processing Service

A simple web service for uploading and processing PDF files.

## Setup Instructions

### 1. Create project structure

```bash
mkdir pdf-service
cd pdf-service
mkdir templates uploads
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. File structure

Your project should look like this:

```
pdf-service/
├── main.py
├── requirements.txt
├── templates/
│   ├── upload.html
│   ├── requests.html
│   └── request_detail.html
└── uploads/          # Created automatically
```

### 4. Run the service

```bash
python main.py
```

Or with uvicorn directly:

```bash
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

### 5. Access the service

Open your browser and go to:

- Upload page: `http://localhost:8000/`
- Requests list: `http://localhost:8000/requests`

## Features (Current)

- ✅ Drag-and-drop PDF file upload
- ✅ Upload progress bar
- ✅ Unique request ID generation
- ✅ Page counting for uploaded PDFs
- ✅ Request list view
- ✅ Individual request details

## Next Steps

You can add:

- Page rotation
- OCR processing
- Headers and footers
- File download functionality
- Automatic cleanup of old files
- Background processing with status updates

## Notes

- Files are stored in `uploads/` directory
- Database is SQLite (`pdf_service.db`)
- Each request gets its own subdirectory
- No authentication yet (add nginx basic auth or similar for production)
