# PixShift on Vercel

PixShift can run as one Vercel project with two services, or as separate
frontend and backend projects. Choose one layout for a deployment.

## One project with two services

The root `vercel.json` defines:

- `app`: Django, public under `/api/`.
- `frontend`: Vite/React, public at `/` and other unmatched paths.

The browser uses same-origin `/api/...` requests, so no CORS configuration or
service binding is needed.

## Separate frontend and backend projects

The frontend project can use the existing Django deployment as its API:

1. Create a second Vercel project from this repository and set its **Root
   Directory** to `frontend`.
2. Use the Vite framework, build command `npm run build -- --mode vercel`, and
   output directory `dist`.
3. `frontend/vercel.json` proxies `/api/...` requests to the backend deployment.
   Update its destination if the backend URL changes.
4. In the Django project's environment variables, set
   `DJANGO_CSRF_TRUSTED_ORIGINS` to the frontend's HTTPS origin. For example:
   `https://pixshift-frontend.vercel.app`. Use the production frontend domain
   for production; add a preview origin when you need to test a preview.

The proxy keeps requests same-origin in the browser, so the existing relative
API URLs and CSRF cookie flow continue to work without CORS. The separate
frontend project does not need `VITE_API_BASE_URL`.

## Django environment variables

Set these in the backend project's **Settings → Environment Variables** for
Preview and Production before deploying:

| Variable | Purpose |
| --- | --- |
| `DJANGO_SECRET_KEY` | Unique secret value; store it as a Vercel environment secret. |
| `DJANGO_DEBUG` | Set to `false` in Preview and Production. |
| `DJANGO_ALLOWED_HOSTS` | Add custom backend domains not covered by Vercel's automatic hostnames; comma-separated, without schemes. |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Required for a separate frontend project; comma-separated HTTPS origins. |

Vercel's `VERCEL_URL` and `VERCEL_PROJECT_PRODUCTION_URL` are added to Django's
allowed hosts automatically. If Django reports `DisallowedHost` for a project
alias, add that hostname to `DJANGO_ALLOWED_HOSTS`.

Vercel imports Django settings during its build, so `DJANGO_SECRET_KEY` must be
available before deploying. Generate a fresh value locally:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(50))"
```

Paste it directly into Vercel. Do not commit it or share it in chat. After
saving environment variables, redeploy; a failed deployment will not update
itself.

## Vercel runtime constraints

The application enforces a 4 MiB per-image and total-request limit to stay below
Vercel Functions' default request-body limit. Requests larger than the platform
limit are rejected before Django can process them.

Conversion audit rows include source and output SHA-256 values. On Vercel, the
audit CSV is written to temporary function storage and is not durable across
function instances or deployments. Each conversion also returns its audit
report to the user.

Conversion locks, rate counters, and progress state are process-local. Vercel
can run multiple function instances, so these controls and progress polling are
not global across concurrent requests.

## Deploy from Windows

From PowerShell in the repository root:

```powershell
Set-Location 'I:\Code\converter'
npx vercel@latest login
npx vercel@latest link
npx vercel@latest deploy
```

For production, use `npx vercel@latest deploy --prod`. The Vercel Services
feature used by the one-project layout is in beta.
