# web/ — the Companion's Next.js interface

The new front end: Next.js 16 (App Router), TypeScript and Tailwind CSS. It is served by the gateway at
<http://127.0.0.1:8100/app>, beside the classic interface at `/`. Pages move here one at a time. Part 1 has
sign-in, the library, the lesson overview and the streamed chat, and the other tabs link to the classic interface.

## Build and run

Node.js 20.9 or newer is needed.

```bash
cd web
npm install
npm run build      # next build (telemetry off) + copies the static files next to the standalone server
```

After that, `run.bat` / `run.command` (the launcher) start it on port 8106 with the rest of the platform. Without
a build, the platform runs as before and `/app` says how to build it. Stop the platform before rebuilding:
Windows locks the running server's files.

`npm run dev` starts a development server on the same port, 8106, with hot reload. It only works while the
launcher isn't running its own built copy there.

## How it fits

- **One origin.** The gateway proxies `/app/*` to this process (`services/gateway/app.py` `web_app()`), so the
  session cookies and `/api` are the same as for the classic interface: no CORS, no second login.
- **Security.** `proxy.ts` sets a CSP with a fresh nonce on every page. Pages are rendered per request (`await
  connection()` in `app/layout.tsx`), which a nonce needs, so Partial Prerendering and Cache Components are off.
- **Privacy.** Next.js telemetry is off at build and run time. Fonts are the system's own, and nothing is fetched
  from outside.

What each file and function does: [docs/FUNCTIONS-AND-CONNECTIONS.md §4.6](../docs/FUNCTIONS-AND-CONNECTIONS.md).
