---
"delvemoar": patch
---

### Security

- API: an account can run its export (`GET /v1/account/export`) 10
  times an hour. Past that it answers 429, with `Retry-After`. The
  export reads everything an account holds, so as a security fix the
  limit takes effect right away, without a deprecation window.
  `RATE_LIMIT_ACCOUNT_EXPORT` changes it. (#178)

### Fixed

- API: exporting an account with thousands of books is several times
  faster, and no longer holds the whole export in memory. The response
  is sent as it is read, so it has no `Content-Length`, and no `ETag`,
  which was different on every export anyway. An export that fails
  part way is cut off, so a client sees a failed download and not a
  short one. (#178)
