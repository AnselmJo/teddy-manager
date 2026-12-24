# Security

Teddy Manager is made for a **home network**. It has no user accounts; the optional 4-digit PIN keeps children out, not attackers.
Do not open it to the internet.

What it does protect against:

- **Other websites** you open in your home network: requests with a foreign `Origin` or an unknown host name are refused
  (`ALLOWED_HOSTS`), pages can't be embedded elsewhere, and a content security policy blocks foreign scripts.
- **Files and addresses from outside:** uploads, podcasts and streams are only read as audio or pictures, with size limits, and
  addresses can't point back into the container.
- **Secrets:** TeddyCloud's password and the AI key are never shown again and are not part of the downloaded backup. They are stored
  in plain text in the data folder.
- **Docker:** the container drops all capabilities it doesn't need. Only `teddy-manager-logs` sees the Docker socket; it returns the
  log of the TeddyCloud container and nothing else.

`/api/import` (for HTTP Shortcuts) needs a random token, shown in the settings, where you can also replace it.

Please report security issues privately via GitHub's “Report a vulnerability” instead of a public issue. Only the latest release gets
fixes.
