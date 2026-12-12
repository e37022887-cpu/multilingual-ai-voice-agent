// One public address for the whole app: /api, /ws and /health go to the FastAPI backend,
// everything else to the Next.js server. Needed so a single tunnel (or domain) serves both,
// cookies stay first-party, and WebSockets work over HTTPS.
//
//   node scripts/serve.mjs            (PORT=8080, BACKEND=http://127.0.0.1:8000, FRONTEND=http://127.0.0.1:3000)
import http from "node:http";
import net from "node:net";

const PORT = Number(process.env.PORT || 8080);
const BACKEND = new URL(process.env.BACKEND || "http://127.0.0.1:8000");
const FRONTEND = new URL(process.env.FRONTEND || "http://127.0.0.1:3000");
const toBackend = (url) => /^\/(api|ws)(\/|$)|^\/health$/.test(url.split("?")[0]);

function forwardedHeaders(req) {
  const h = { ...req.headers };
  const ip = req.socket.remoteAddress || "";
  h["x-forwarded-for"] = h["x-forwarded-for"] ? `${h["x-forwarded-for"]}, ${ip}` : ip;
  h["x-forwarded-proto"] = h["x-forwarded-proto"] || "http";
  h["x-forwarded-host"] = h["x-forwarded-host"] || h.host || "";
  return h;
}

const server = http.createServer((req, res) => {
  const target = toBackend(req.url) ? BACKEND : FRONTEND;
  const up = http.request(
    { hostname: target.hostname, port: target.port, path: req.url, method: req.method, headers: forwardedHeaders(req) },
    (r) => {
      res.writeHead(r.statusCode || 502, r.headers);
      r.pipe(res);
    },
  );
  up.on("error", (e) => {
    if (!res.headersSent) res.writeHead(502, { "content-type": "text/plain" });
    res.end(`Upstream unavailable (${target.host}): ${e.code || e.message}`);
  });
  req.pipe(up);
});

// WebSocket upgrades: replay the request line and headers to the upstream, then pipe bytes both ways.
server.on("upgrade", (req, socket, head) => {
  const target = toBackend(req.url) ? BACKEND : FRONTEND;
  const up = net.connect(Number(target.port), target.hostname, () => {
    const headers = forwardedHeaders(req);
    let raw = `${req.method} ${req.url} HTTP/1.1\r\n`;
    for (const [k, v] of Object.entries(headers)) {
      for (const val of Array.isArray(v) ? v : [v]) raw += `${k}: ${val}\r\n`;
    }
    up.write(raw + "\r\n");
    if (head?.length) up.write(head);
    up.pipe(socket);
    socket.pipe(up);
  });
  const close = () => {
    socket.destroy();
    up.destroy();
  };
  up.on("error", close);
  socket.on("error", close);
  up.on("close", () => socket.end());
  socket.on("close", () => up.end());
});

server.listen(PORT, "127.0.0.1", () => {
  console.log(`Serving on http://127.0.0.1:${PORT}  (backend ${BACKEND.host}, frontend ${FRONTEND.host})`);
});
