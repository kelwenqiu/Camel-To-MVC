# API review scope (Markdown table sample)

| repo | method | path | handler | file | auth_hint |
|---|---|---|---|---|---|
| orders-api | GET | /health | health | app/main.py | anonymous |
| orders-api | GET | /v1/orders/{order_id} | get_order | app/main.py | Bearer JWT |
| orders-api | GET | /v1/orders/search | search_orders | app/main.py | Bearer JWT |
| orders-api | POST | /v1/orders/{order_id}/refund | refund_order | app/main.py | Bearer JWT |
| orders-api | POST | /v1/orders/{order_id}/receipt | send_receipt | app/main.py | Bearer JWT |
| orders-api | GET | /v1/orders/export | export_orders | app/main.py | Bearer JWT |
| admin-bff | GET | /api/admin/users | listUsers | src/server.js | Bearer JWT |
| admin-bff | PATCH | /api/admin/users/{id} | updateUser | src/server.js | Bearer JWT |
| admin-bff | POST | /api/admin/reports/export | exportReport | src/server.js | Bearer JWT |
| admin-bff | GET | /api/admin/users/{id}/avatar | getAvatar | src/server.js | Bearer JWT |
