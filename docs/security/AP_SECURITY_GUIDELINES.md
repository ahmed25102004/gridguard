# API Security Guidelines - GridGuard

## 1. Overview
This document outlines the security practices for the GridGuard API (Sprint 3, Lane 6). All endpoints must adhere to these guidelines to mitigate OWASP API Top 10 risks.

## 2. Security Headers
- *HSTS*: Enforced via SecurityHeadersMiddleware.
- *CSP*: Restricts script sources to 'self'.
- *X-Content-Type-Options*: Set to nosniff.
- *X-Frame-Options*: Set to DENY.

## 3. Input Validation & Sanitization
- *Pydantic v2*: All input schemas must inherit from StrictBaseModel (with extra='forbid') to prevent Mass Assignment.
- *XSS Prevention*: Use sanitize_html_input from helpers/sanitizer.py for any string field that will be rendered in HTML.
- *SQL Injection*: 
    - *Strict Rule*: Never use raw SQL string formatting.
    - Always use SQLAlchemy ORM.
    - Additional layer: check_sql_injection_patterns can be used as a WAF-like check.

## 4. CI/CD Pipeline
- *Bandit*: Runs as a SAST tool to check for vulnerabilities. The pipeline fails if any high-severity issue is found.
- *OWASP ZAP*: Runs an automated scan against the API endpoints during CI.
