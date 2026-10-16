import type { NextConfig } from "next";

// The Next.js front end runs behind the Companion's gateway, under /app, beside the classic interface at /.
// The browser sees one origin, so the session cookies and the /api routes work unchanged.
// cacheComponents / partialPrefetching stay off: partial prerendering can't carry the per-request nonce the CSP
// in proxy.ts needs (Next.js docs, "Content Security Policy": PPR is incompatible with nonce-based CSP).
// COMPANION_WEB_DIST builds somewhere other than .next, so a test build doesn't disturb a running instance.
const nextConfig: NextConfig = {
  basePath: "/app",
  distDir: process.env.COMPANION_WEB_DIST || ".next",
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
