# Security

Auditarr moves files in your media library and holds API keys for your other apps, so please report anything security-relevant privately rather than in a public issue: use GitHub's "Report a vulnerability" button on the Security tab of this repository.

What is in place today: a built-in sign-in (Setup tab, step 4) with hashed passwords and signed session cookies; API keys stored in Auditarr's own database and never echoed back; a token-protected webhook; a reverse proxy's `Remote-User` header believed only with `TRUST_PROXY_AUTH=1` and only from a private address; changes taken only from Auditarr's own page (a request another website makes the browser send is refused); a read-only mode used for every staged update; nothing deleted directly (trash with a countdown). The full test harness is described in `docs/TESTING.md`.
