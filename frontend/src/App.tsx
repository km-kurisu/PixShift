import { useMemo, useState } from "react";

const formats = ["JPEG", "PNG", "WEBP", "TIFF", "BMP"] as const;
const maxBatchBytes: number | null = import.meta.env.VITE_MAX_BATCH_BYTES ?? null;
const maxFileBytes: number | null = import.meta.env.VITE_MAX_FILE_BYTES ?? null;
const maxBatchMiB =
  maxBatchBytes === null ? null : maxBatchBytes / (1024 * 1024);
const maxFileMiB =
  maxFileBytes === null ? null : maxFileBytes / (1024 * 1024);
const maxFiles = 50;
type OutputFormat = (typeof formats)[number];
type FileStatus = "queued" | "processing" | "success" | "failed" | "uploading";

type ConversionReport = {
  error?: string;
  audit_warning?: string;
  results?: Array<{
    original_filename: string;
    status: string;
    message: string;
  }>;
};

type ProgressResponse = {
  status: "running" | "complete";
  files: Array<{
    filename: string;
    status: FileStatus;
    message: string;
  }>;
};

function getCsrfToken(): string {
  const token = document.cookie
    .split("; ")
    .find((cookie) => cookie.startsWith("csrftoken="))
    ?.split("=")[1];
  return token ? decodeURIComponent(token) : "";
}

async function ensureCsrfToken(): Promise<string> {
  if (!getCsrfToken()) {
    const response = await fetch("/api/csrf/", { credentials: "same-origin" });
    if (!response.ok) {
      throw new Error("Could not initialize the local request protection token.");
    }
  }
  return getCsrfToken();
}

function formatBytes(bytes: number): string {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function getFileIssue(file: File): string {
  const extension = file.name.split(".").pop()?.toLowerCase();
  if (!["jpg", "jpeg", "webp", "png", "tif", "tiff", "bmp"].includes(extension ?? "")) {
    return "Unsupported file type";
  }
  if (maxFileBytes !== null && file.size > maxFileBytes) {
    return `Exceeds ${maxFileMiB} MiB per-file limit`;
  }
  return "";
}

function requestConversion(
  formData: FormData,
  csrfToken: string,
  jobId: string,
  onUploadProgress: (progress: number) => void,
): Promise<XMLHttpRequest> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", "/api/convert/");
    request.responseType = "blob";
    request.setRequestHeader("X-CSRFToken", csrfToken);
    request.setRequestHeader("X-Conversion-Job", jobId);
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) {
        onUploadProgress(Math.round((event.loaded / event.total) * 100));
      }
    };
    request.onload = () => resolve(request);
    request.onerror = () => reject(new Error("The local conversion request failed."));
    request.onabort = () => reject(new Error("The conversion request was cancelled."));
    request.send(formData);
  });
}

export default function App() {
  const [files, setFiles] = useState<File[]>([]);
  const [fileProgress, setFileProgress] = useState<
    Array<{ status: FileStatus; message: string }>
  >([]);
  const [targetFormat, setTargetFormat] = useState<OutputFormat>("WEBP");
  const [busy, setBusy] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const totalSize = useMemo(
    () => files.reduce((total, file) => total + file.size, 0),
    [files],
  );
  const fileIssues = useMemo(() => files.map(getFileIssue), [files]);

  function addFiles(incoming: File[]) {
    if (busy || incoming.length === 0) return;
    const combined = [...files, ...incoming];
    if (combined.length > maxFiles) {
      setError(`A batch can contain at most ${maxFiles} images. Remove files before adding more.`);
      return;
    }
    setFiles(combined);
    setFileProgress([]);
    setError("");
    setMessage("");
  }

  function removeFile(index: number) {
    setFiles(files.filter((_, fileIndex) => fileIndex !== index));
    setFileProgress([]);
    setError("");
    setMessage("");
  }

  function clearBatch() {
    if (busy) return;
    setFiles([]);
    setFileProgress([]);
    setError("");
    setMessage("");
  }

  async function convert() {
    if (!files.length) {
      setError("Choose at least one image to get started.");
      return;
    }
    if (maxBatchBytes !== null && totalSize > maxBatchBytes) {
      setError(`A batch cannot exceed the ${maxBatchMiB} MiB total upload limit.`);
      return;
    }
    if (fileIssues.some(Boolean)) {
      setError("Remove or replace files marked with an issue before converting.");
      return;
    }

    setBusy(true);
    setError("");
    setMessage("Uploading images and preparing conversion…");
    setUploadProgress(0);
    setFileProgress(files.map(() => ({ status: "uploading", message: "Waiting to upload" })));

    const formData = new FormData();
    formData.set("target_format", targetFormat);
    files.forEach((file) => formData.append("images", file));
    const jobId = crypto.randomUUID();
    let pollTimer: number | undefined;

    const refreshProgress = async () => {
      try {
        const response = await fetch(`/api/progress/${jobId}/`, {
          credentials: "same-origin",
        });
        if (response.status === 404) return;
        if (!response.ok) throw new Error("Could not retrieve conversion progress.");
        const progress = (await response.json()) as ProgressResponse;
        setFileProgress(
          progress.files.map((file) => ({
            status: file.status,
            message: file.message,
          })),
        );
        if (progress.status === "complete" && pollTimer !== undefined) {
          window.clearInterval(pollTimer);
          pollTimer = undefined;
        }
      } catch {
        setError("Live per-image progress is temporarily unavailable; conversion may continue.");
      }
    };

    try {
      const csrfToken = await ensureCsrfToken();
      pollTimer = window.setInterval(() => void refreshProgress(), 400);
      const response = await requestConversion(
        formData,
        csrfToken,
        jobId,
        setUploadProgress,
      );
      if (pollTimer !== undefined) {
        window.clearInterval(pollTimer);
        pollTimer = undefined;
      }
      await refreshProgress();

      if (response.status < 200 || response.status >= 300) {
        const body = await (response.response as Blob).text();
        let report: ConversionReport = { error: body || "Conversion failed." };
        try {
          report = JSON.parse(body) as ConversionReport;
        } catch {
          report = { error: body || "Conversion failed." };
        }
        const failed = report.results?.length
          ? ` ${report.results.map((item) => `${item.original_filename}: ${item.message}`).join(" ")}`
          : "";
        const auditWarning = report.audit_warning ? ` ${report.audit_warning}` : "";
        throw new Error(`${report.error ?? "Conversion failed."}${failed}${auditWarning}`);
      }

      const converted = response.getResponseHeader("X-Converted-Count") ?? "0";
      const failed = response.getResponseHeader("X-Failed-Count") ?? "0";
      const download = response.response as Blob;
      const url = URL.createObjectURL(download);
      const link = document.createElement("a");
      link.href = url;
      link.download =
        response.getResponseHeader("X-Output-Filename") ?? "converted-images.zip";
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);

      const auditStatus = response.getResponseHeader("X-Audit-Status");
      const auditWarning =
        auditStatus === "temporary"
          ? " Audit logs are temporary on Vercel and are not durable."
          : auditStatus === "unavailable"
            ? " Audit logging could not be confirmed; check audit storage configuration."
            : "";
      setMessage(
        converted === "1" && failed === "0"
          ? `Image converted and downloaded.${auditWarning}`
          : `${converted} images converted and downloaded. ${
              failed === "0" ? "" : `${failed} file(s) failed; see the report in the ZIP.`
            }${auditWarning}`,
      );
    } catch (caught) {
      const message =
        caught instanceof Error ? caught.message : "The conversion request failed.";
      setError(message);
      setMessage("");
      setFileProgress((current) =>
        current.map((item) =>
          item.status === "success" || item.status === "failed"
            ? item
            : { status: "failed", message },
        ),
      );
    } finally {
      if (pollTimer !== undefined) window.clearInterval(pollTimer);
      setBusy(false);
    }
  }

  return (
    <main className="shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="PixShift home">
          <span className="brand-mark" aria-hidden="true">
            PS
          </span>
          <span>PIXSHIFT / IMAGE CONVERTER</span>
        </a>
        <a className="audit-link" href="/api/audit-log/">
          Download audit log <span aria-hidden="true">↗</span>
        </a>
      </header>

      <section className="hero">
        <p className="eyebrow">IMAGES ARE UPLOADED FOR CONVERSION</p>
        <h1>
          Online image converter
        </h1>
        <p className="hero-copy">
          Convert JPG, PNG, WebP, TIFF, and BMP images to any supported format.
          Upload one image or a batch of up to 50 files, choose an output format,
          and download the results.
        </p>
      </section>

      <section className="converter-card" aria-labelledby="convert-heading">
        <div className="card-heading">
          <div>
            <p className="eyebrow">01 / ADD FILES</p>
            <h2 id="convert-heading">Convert a single image or batch</h2>
          </div>
          <span className="limit-badge">
            {maxBatchMiB === null
              ? "UP TO 50 FILES · NO FILE-SIZE LIMIT"
              : `UP TO 50 FILES · ${maxBatchMiB} MIB / BATCH`}
          </span>
        </div>

        <label
          className={`drop-zone${dragActive ? " is-dragging" : ""}`}
          htmlFor="images"
          onDragEnter={(event) => {
            event.preventDefault();
            if (!busy) setDragActive(true);
          }}
          onDragOver={(event) => event.preventDefault()}
          onDragLeave={(event) => {
            event.preventDefault();
            if (
              !(event.relatedTarget instanceof Node) ||
              !event.currentTarget.contains(event.relatedTarget)
            ) {
              setDragActive(false);
            }
          }}
          onDrop={(event) => {
            event.preventDefault();
            setDragActive(false);
            addFiles(Array.from(event.dataTransfer.files));
          }}
        >
          <span className="upload-icon" aria-hidden="true">
            +
          </span>
          <span className="drop-title">Drop images here or choose from your device</span>
          <span className="drop-hint">
            Add more files at any time · JPG / JPEG / WEBP / PNG / TIFF / BMP
          </span>
          <input
            id="images"
            type="file"
            multiple
            disabled={busy}
            accept=".jpg,.jpeg,.webp,.png,.tif,.tiff,.bmp,image/jpeg,image/webp,image/png,image/tiff,image/bmp"
            onChange={(event) => {
              addFiles(Array.from(event.currentTarget.files ?? []));
              event.currentTarget.value = "";
            }}
          />
        </label>

        {files.length > 0 && (
          <div className="file-summary" aria-live="polite">
            <strong>
              {files.length} selected <span>·</span> {formatBytes(totalSize)} total
            </strong>
            <div className="batch-actions">
              <label className="add-more-button" htmlFor="images">
                + Add more
              </label>
              <button
                className="text-button"
                disabled={busy}
                onClick={clearBatch}
                type="button"
              >
                Clear batch
              </button>
            </div>
            {maxBatchBytes !== null && totalSize > maxBatchBytes && (
              <p className="file-issue">Batch exceeds the {maxBatchMiB} MiB total limit.</p>
            )}
            {busy && (
              <div className="upload-meter">
                <span>Uploading batch</span>
                <progress max={100} value={uploadProgress} />
                <span>{uploadProgress}%</span>
              </div>
            )}
            <ul className="file-list">
              {files.map((file, index) => {
                const progress = fileProgress[index];
                const issue = fileIssues[index];
                const status = issue
                  ? "Needs attention"
                  : progress?.status === "success"
                    ? "Converted"
                    : progress?.status === "failed"
                      ? "Failed"
                      : progress?.status === "processing"
                        ? "Converting"
                        : progress?.status === "queued"
                          ? "Queued"
                          : progress?.status === "uploading"
                            ? "Uploading"
                            : "Ready";
                const statusMessage = issue || progress?.message;
                return (
                  <li className="file-row" key={`${file.name}-${file.size}-${file.lastModified}-${index}`}>
                    <span className="file-name">{file.name}</span>
                    <span className="file-size">{formatBytes(file.size)}</span>
                    <span
                      className={`file-status ${
                        issue || progress?.status === "failed"
                          ? "status-failed"
                          : progress?.status === "success"
                            ? "status-success"
                            : ""
                      }`}
                    >
                      {status}
                    </span>
                    {!busy && (
                      <button
                        aria-label={`Remove ${file.name}`}
                        className="remove-file"
                        onClick={() => removeFile(index)}
                        type="button"
                      >
                        ×
                      </button>
                    )}
                    {statusMessage && (
                      <span className="file-message">{statusMessage}</span>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        <div className="options-row">
          <label className="format-control" htmlFor="format">
            <span className="eyebrow">02 / OUTPUT FORMAT</span>
            <select
              id="format"
              disabled={busy}
              onChange={(event) => setTargetFormat(event.target.value as OutputFormat)}
              value={targetFormat}
            >
              {formats.map((format) => (
                <option key={format} value={format}>
                  {format}
                </option>
              ))}
            </select>
          </label>
          <div className="delivery-note">
            <span className="eyebrow">03 / DELIVERY</span>
            <p>
              {files.length === 1
                ? "One converted image downloads directly"
                : "Converted files + CSV report in one ZIP"}
            </p>
          </div>
        </div>

        {targetFormat === "JPEG" && (
          <p className="notice">
            JPEG is lossy. Quality 95 is used; transparent areas are placed on
            white. The original is never changed.
          </p>
        )}
        {targetFormat === "WEBP" && (
          <p className="notice">
            WebP uses lossless encoding to preserve image pixels; output files
            may be larger than the originals.
          </p>
        )}

        <button
          className="convert-button"
          disabled={
            busy ||
            files.length === 0 ||
            (maxBatchBytes !== null && totalSize > maxBatchBytes) ||
            fileIssues.some(Boolean)
          }
          onClick={convert}
          type="button"
        >
          {busy
            ? "CONVERTING…"
            : files.length === 1
              ? "CONVERT & DOWNLOAD IMAGE"
              : "CONVERT & DOWNLOAD"}
          <span aria-hidden="true">→</span>
        </button>

        {message && (
          <p className="status-message" role="status">
            {message}
          </p>
        )}
        {error && (
          <p className="error-message" role="alert">
            {error}
          </p>
        )}
      </section>

      <footer>
        <span>SERVER-SIDE PROCESSING · NO ACCOUNT REQUIRED</span>
        <span>Original files remain untouched</span>
      </footer>
    </main>
  );
}
