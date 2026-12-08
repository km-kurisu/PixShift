# PixShift on Vercel

PixShift is configured as a Vercel multi-service project in `vercel.json`:

- `app` is the Django backend, exposed under `/api/`.
- `frontend` is the Vite/React app, exposed on `/` and every path not matched by
  the API rewrite. Its build overrides Vite's local `/static/` base so assets
  are served from the Vercel frontend root.
- The frontend calls `/api/...` from the browser using same-origin URLs. This is
  public routing, not a server-to-server call, so there is no service binding.

## Required Vercel environment

Configure these values in the Vercel project settings before deploying:

| Variable | Purpose |
| --- | --- |
| `DJANGO_SECRET_KEY` | Unique secret value; store it as a Vercel environment secret. |
| `DJANGO_ALLOWED_HOSTS` | Add any custom domain not covered by Vercel's `VERCEL_URL` and `VERCEL_PROJECT_PRODUCTION_URL`. Use comma-separated hostnames without schemes. |
| `AUDIT_BLOB_URL` | Azure Blob URL for the private audit CSV if audit logs must persist. |
| `AZURE_TENANT_ID` | Tenant for the Azure service principal. |
| `AZURE_CLIENT_ID` | Client ID for the Azure service principal. |
| `AZURE_CLIENT_SECRET` | Client secret; store it as a Vercel environment secret. |

The Azure service principal needs `Storage Blob Data Contributor` on the audit
storage account. App Service managed identity is not available to Vercel. If
Blob Storage is not configured, the application writes to the function's
temporary directory and marks conversions as non-durably audited in the UI.
Logs may not be available to later function instances and should not be treated
as a persistent audit record.

Vercel's `VERCEL_URL` and `VERCEL_PROJECT_PRODUCTION_URL` are added to Django's
allowed hosts automatically, and their presence makes production security
settings the default. Set `DJANGO_DEBUG=false` explicitly as well if desired.

## Upload and runtime constraints

The application is configured for a 4 MiB per-image and total-request limit to
stay below Vercel Functions' 4.5 MB default request-body limit. A 20 MiB
request-body limit is in public beta for Pro projects with Fluid Compute and
4 GB function memory, enabled using `VERCEL_SUPPORT_LARGE_REQUEST_BODY=1`.
Requests larger than the configured app cap are rejected by PixShift; requests
over the platform limit are rejected before Django can process them. The 4 MiB
cap is a Vercel-specific reduction from the previous Azure deployment limits.

The conversion lock, rate counter, and progress state are process-local. Vercel
can run multiple function instances, so these controls and progress polling are
not global across concurrent requests. The current progress UI tolerates a
missing progress response, but rate limiting will not be a deployment-wide
quota.

## Deploy from Windows

From PowerShell, in the repository root:

```powershell
Set-Location 'I:\Code\converter'
npx vercel@latest login
npx vercel@latest link
```

Complete the browser login. When linking, select your Vercel account/team and
either choose an existing project or create one for PixShift. The `app` and
`frontend` services are configured inside this single Vercel project.

Before deploying, open the project's **Settings → Environment Variables** and
add:

- `DJANGO_SECRET_KEY` with a strong unique value. Generate one locally with
  `python -c "import secrets; print(secrets.token_urlsafe(50))"` and paste it
  directly into Vercel. Do not commit it or share it in chat.
- `DJANGO_DEBUG` set to `false`.

Apply these to Production and Preview if you want both deployment types to
work. `VERCEL_URL` and `VERCEL_PROJECT_PRODUCTION_URL` are allowed automatically;
add `DJANGO_ALLOWED_HOSTS` only if you attach a custom domain. Azure Blob
environment variables are optional, but without them audit logs are temporary
and non-durable as described above.

### Fix `DJANGO_SECRET_KEY must be configured`

Vercel imports Django settings during its build, so the secret must be available
to the deployment before running `vercel deploy`. Generate a value locally:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(50))"
```

In the Vercel project's **Settings → Environment Variables**, add
`DJANGO_SECRET_KEY`, paste the generated value, and select **Preview** and
**Production**. Add `DJANGO_DEBUG` with value `false` for those environments
too. Do not commit the secret. After saving the variables, rerun the deployment;
the failed build will not update itself.

Run the services locally, if desired, then deploy to a preview URL:

```powershell
npx vercel@latest dev
npx vercel@latest deploy
```

After confirming that the preview loads and a conversion works with a total
upload no larger than 4 MiB, publish to Production:

```powershell
npx vercel@latest deploy --prod
```

The Vercel Services feature is in beta. Requests above the app's configured
4 MiB cap will not be accepted by this deployment.
