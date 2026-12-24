# Security

Teddy Manager is made for a **home network**. It has no user accounts; the optional 4-digit PIN keeps children out, not attackers.
Do not open it to the internet.

What it does protect against:

- **Other websites** you open in your home network: requests with a foreign `Origin` or an unknown host name are refused
  (`ALLOWED_HOSTS`), pages can't be embedded elsewhere, and a content security policy blocks foreign scripts.
- **Files and addresses from outside:** uploads, podcasts and streams are only read as audio or pictures, with size limits, and
  addresses can't point back into the container.
- **Secrets:** TeddyCloud's password and the keys for AI, YouTube and notifications are encrypted in the database (AES-256-GCM). The key is
  in `secret.key` in the data folder, so this protects copies of the database, not a stolen server. They are never shown again and are
  in no backup you download. Backups can be encrypted with a password (scrypt, AES-256-GCM).
- **Docker:** the container drops all capabilities it doesn't need. Only `teddy-manager-logs` sees the Docker socket. It gives out the log
  of the TeddyCloud container and can replace Teddy Manager by the newest version of the same image, nothing else.
- **HTTPS:** the certificate authority is created on your server and is limited to names and addresses of a home network, so its key could
  not be used for other websites. Still, only install it on devices of your own.
- **Origin:** images are built by GitHub from this repository, dependencies are pinned with hashes, and every image has a signed proof of
  origin (`gh attestation verify oci://ghcr.io/anselmjo/teddy-manager:latest --owner AnselmJo`).

What it does not protect against: other people in your home network. Without a PIN everybody there can use the app; with one, HTTP
connections can still be read along. Use HTTPS and a PIN if that matters to you.

`/api/import` (for HTTP Shortcuts) needs a random token, shown in the settings, where you can also replace it.

## Report a vulnerability

Please use [“Report a vulnerability”](https://github.com/AnselmJo/teddy-manager/security/advisories/new) instead of a public issue. You
get an answer within a week. Once a fix is released, the report is published with credit to you, if you like. Only the latest release
gets fixes.
