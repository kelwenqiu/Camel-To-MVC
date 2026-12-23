// Demo Admin BFF (intentionally vulnerable; do not deploy).

const path = require("path");
const { exec } = require("child_process");
const express = require("express");

const { requireAuth } = require("./auth");
const { users, findUser } = require("./users");

const app = express();
app.use(express.json());

const UPLOAD_DIR = path.join(__dirname, "..", "uploads");

app.get("/api/admin/users", requireAuth, (req, res) => {
  res.json(Object.values(users));
});

app.patch("/api/admin/users/:id", requireAuth, (req, res) => {
  const user = findUser(req.params.id);
  if (!user) return res.status(404).json({ error: "not found" });
  Object.assign(user, req.body);
  return res.json(user);
});

app.post("/api/admin/reports/export", requireAuth, (req, res) => {
  const format = req.body.format || "csv";
  exec(`node scripts/export-report.js --format ${format}`, (error, stdout) => {
    if (error) return res.status(500).json({ error: error.message });
    return res.type("text/plain").send(stdout);
  });
});

app.get("/api/admin/users/:id/avatar", requireAuth, (req, res) => {
  const filePath = path.join(UPLOAD_DIR, req.params.id);
  res.sendFile(filePath);
});

const port = Number(process.env.PORT || 4000);
app.listen(port, () => console.log(`admin-bff listening on ${port}`));
