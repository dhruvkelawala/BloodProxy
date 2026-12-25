// A Claude-shaped server that speaks HTTP/2 with TLS. Prints its port; GET /count tells what it saw.
import http2 from "node:http2"; import fs from "node:fs";
const dir = process.argv[2]; let sessions = 0, open = 0; const seen = {};
const server = http2.createSecureServer({ key: fs.readFileSync(dir + "/s.key"), cert: fs.readFileSync(dir + "/s.pem"), allowHTTP1: true });
server.on("session", () => sessions++);
server.on("request", (q, a) => {
  if (q.url === "/count") return a.end(JSON.stringify({ sessions, seen, open }));
  seen[q.httpVersion] = (seen[q.httpVersion] || 0) + 1; open++; a.on("close", () => open--);
  let raw = ""; q.on("data", d => raw += d); q.on("end", () => {
    const mark = /!slow:(\d+):([\d.]+):(\d+)!/.exec(raw) || [0, 2, 0, 0], n = +mark[1]; let i = 0;
    const say = (type, d) => a.write(`event: ${type}\ndata: ${JSON.stringify({ type, ...d })}\n\n`);
    a.writeHead(200, { "content-type": "text/event-stream" });
    say("message_start", { message: { id: "m", type: "message", role: "assistant", model: "claude-opus-5-6", content: [], stop_reason: null, usage: { input_tokens: 1, output_tokens: 1 } } });
    say("content_block_start", { index: 0, content_block: { type: "text", text: "" } });
    const step = () => {
      if (a.destroyed) return;
      if (i < n) { say("content_block_delta", { index: 0, delta: { type: "text_delta", text: `<${i++}>` + "x".repeat(+mark[3]) } }); return setTimeout(step, mark[2] * 1000); }
      say("content_block_stop", { index: 0 }); say("message_delta", { delta: { stop_reason: "end_turn", stop_sequence: null }, usage: { output_tokens: 4 } }); say("message_stop", {}); a.end();
    }; step();
  });
});
server.listen(0, "127.0.0.1", () => console.log(server.address().port));
