// The launcher's health check for this process (GET /app/healthz).
export function GET() {
  return Response.json({ ok: true, service: "web" });
}
