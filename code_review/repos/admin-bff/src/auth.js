// Demo authentication middleware (intentionally vulnerable).

const jwt = require("jsonwebtoken");

const JWT_SECRET = "dev-secret-change-me";

function requireAuth(req, res, next) {
  const header = req.headers.authorization || "";
  const token = header.startsWith("Bearer ") ? header.slice(7) : "";
  try {
    req.user = jwt.verify(token, JWT_SECRET);
    return next();
  } catch (err) {
    return res.status(401).json({ error: "unauthorized" });
  }
}

function requireAdmin(req, res, next) {
  if (req.user && req.user.role === "admin") return next();
  return res.status(403).json({ error: "forbidden" });
}

module.exports = { requireAuth, requireAdmin, JWT_SECRET };
