"""Shared constants and controlled vocabularies for the review pipeline."""

from __future__ import annotations

ONTOLOGY_VERSION = "1.0.0"
SCHEMA_VERSION = "1.0"
TOOL_VERSION = "1.0.0"

API_CATEGORY_IDS = [
    "API1:2023",
    "API2:2023",
    "API3:2023",
    "API4:2023",
    "API5:2023",
    "API6:2023",
    "API7:2023",
    "API8:2023",
    "API9:2023",
    "API10:2023",
]

WEB_CATEGORY_IDS = [
    "A01:2025",
    "A02:2025",
    "A03:2025",
    "A04:2025",
    "A05:2025",
    "A06:2025",
    "A07:2025",
    "A08:2025",
    "A09:2025",
    "A10:2025",
]

ALL_CATEGORY_IDS = API_CATEGORY_IDS + WEB_CATEGORY_IDS

CATEGORY_NAMES = {
    "API1:2023": "Broken Object Level Authorization",
    "API2:2023": "Broken Authentication",
    "API3:2023": "Broken Object Property Level Authorization",
    "API4:2023": "Unrestricted Resource Consumption",
    "API5:2023": "Broken Function Level Authorization",
    "API6:2023": "Unrestricted Access to Sensitive Business Flows",
    "API7:2023": "Server Side Request Forgery",
    "API8:2023": "Security Misconfiguration",
    "API9:2023": "Improper Inventory Management",
    "API10:2023": "Unsafe Consumption of APIs",
    "A01:2025": "Broken Access Control",
    "A02:2025": "Security Misconfiguration",
    "A03:2025": "Software Supply Chain Failures",
    "A04:2025": "Cryptographic Failures",
    "A05:2025": "Injection",
    "A06:2025": "Insecure Design",
    "A07:2025": "Authentication Failures",
    "A08:2025": "Software or Data Integrity Failures",
    "A09:2025": "Security Logging and Alerting Failures",
    "A10:2025": "Mishandling of Exceptional Conditions",
}

AUTH_DIMENSIONS = [
    "authentication",
    "object_level",
    "function_level",
    "property_level",
]

AUTH_DIMENSION_LABELS = {
    "authentication": "Authentication",
    "object_level": "Object-level authorization (BOLA)",
    "function_level": "Function-level authorization (BFLA)",
    "property_level": "Property-level authorization (BOPLA)",
}

AUTH_STATUSES = ["pass", "fail", "not_applicable", "not_assessed"]
COVERAGE_STATUSES = ["checked_no_issue", "issue_found", "not_applicable", "needs_context", "not_assessed"]
REVIEW_STATUSES = ["reviewed", "partial", "not_reviewed"]
SEVERITIES = ["critical", "high", "medium", "low", "info"]
SEVERITY_RANK = {"critical": 5, "high": 4, "medium": 3, "low": 2, "info": 1}
CONFIDENCES = ["high", "medium", "low"]
HTTP_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD", "ANY"]
TASK_STATES = ["pending", "dispatched", "needs_fix", "failed", "done"]

DEFAULT_EXCLUDES = [
    "**/.git/**",
    "**/node_modules/**",
    "**/vendor/**",
    "**/dist/**",
    "**/build/**",
    "**/target/**",
    "**/coverage/**",
    "**/__pycache__/**",
    "**/.venv/**",
    "**/venv/**",
    "**/.security-review/**",
]
