// In-memory demo data.

const users = {
  "u-1": {
    id: "u-1",
    email: "alice@example.test",
    role: "customer",
    tenantId: "tenant-a",
    passwordHash: "$2b$10$demo-hash-not-a-real-password",
  },
  "u-2": {
    id: "u-2",
    email: "bob@example.test",
    role: "customer",
    tenantId: "tenant-b",
    passwordHash: "$2b$10$demo-hash-not-a-real-password",
  },
};

function findUser(id) {
  return users[id];
}

module.exports = { users, findUser };
