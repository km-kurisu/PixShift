import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  const vercelMode = mode === "vercel";

  return {
    plugins: [react()],
    base: vercelMode ? "/" : "/static/",
    define: {
      "import.meta.env.VITE_MAX_BATCH_BYTES": JSON.stringify(
        vercelMode ? 4 * 1024 * 1024 : 500 * 1024 * 1024,
      ),
      "import.meta.env.VITE_MAX_FILE_BYTES": JSON.stringify(
        vercelMode ? 4 * 1024 * 1024 : 100 * 1024 * 1024,
      ),
    },
    server: {
      host: "127.0.0.1",
      proxy: vercelMode
        ? undefined
        : {
            "/api": "http://127.0.0.1:8000",
          },
    },
  };
});
