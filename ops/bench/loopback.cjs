// Fail closed before DNS or socket creation. No responses or CLI code patched.
const net = require("node:net");
const original = net.Socket.prototype.connect;
net.Socket.prototype.connect = function (...args) {
  const first = Array.isArray(args[0]) ? args[0][0] : args[0];
  const { host, port } = typeof first === "object" ? first : { port: first, host: args[1] };
  if (host !== "127.0.0.1" || String(port) !== process.env.BENCH_PORT || !port) {
    throw new Error("Non-fixture connection blocked");
  }
  return original.apply(this, args);
};
