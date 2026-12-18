# PixShift

PixShift is a lightweight image converter built with Django, Pillow, React, and
TypeScript. It runs locally at `http://127.0.0.1:8000` and processes images on
your computer without sending them to an external service.

## Start

On Windows, run `start.bat`. The first run creates a virtual environment,
installs Python and JavaScript dependencies, builds the UI, and starts the app.
Open the URL printed in the terminal. Stop the server with Ctrl+C.

Requirements: Python 3.10+ and Node.js 20+ with npm.

## Supported conversions

The app accepts JPG/JPEG, PNG, WebP, TIFF, and BMP files and can convert them to
any of those formats. Batches support three or more files, with a 50-file
maximum and no per-file or total byte-size limit when running locally. Images
are limited to 40 megapixels for safe processing. The Vercel configuration
applies a 4 MiB per-file and batch limit to fit its function request limit.
Successful outputs and a per-batch CSV report are downloaded as a ZIP; a single
converted image downloads directly.
The interface supports drag-and-drop, adding and removing files, upload
progress, and per-image conversion results. Originals are never overwritten.

Lossless formats use lossless settings where available. JPEG uses quality 95
and is lossy; transparent pixels are placed on a white background. WebP is
encoded losslessly by default and may produce larger files. Animated and
multi-page images are rejected rather than silently flattened.

Conversion runs on the CPU with at most two workers to bound memory use; GPU
acceleration is not included because Pillow does not provide a GPU conversion
backend without additional heavyweight dependencies.

Every attempted conversion is appended to `data/conversion_log.csv`. The log
includes source and output SHA-256 values when available, formats, status, and
any warnings or errors. Use **Download audit log** in the app to download it.
Vercel stores the log only in temporary function storage, so it is not durable;
see the Vercel guide.

## Development

Run the backend and frontend separately for UI development:

1. Install Python dependencies with `python -m pip install -r requirements.txt`.
2. Start Django with `python manage.py runserver 127.0.0.1:8000`.
3. In `frontend`, run `npm install` and `npm run dev`.
4. Open the Vite URL, usually `http://127.0.0.1:5173`.

Build the production UI with `npm run build` from `frontend`.

For the Vercel multi-service deployment configuration and platform constraints,
see [VERCEL_DEPLOYMENT.md](./VERCEL_DEPLOYMENT.md).
