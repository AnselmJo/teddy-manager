# Roadmap

What comes next, most important first. No dates, this is a hobby project. Vote with a thumbs-up on the
[issues](https://github.com/AnselmJo/teddy-manager/issues) or open a new one.

## Done in 0.2.0

- [x] Security review, encrypted secrets and backups, HTTPS
- [x] Installer, uninstaller, setup check, update and restore in the app
- [x] Withstands new versions of TeddyCloud: check before writing, own encoder, automatic tests against its `develop` branch
- [x] Status page and notifications
- [x] Take over existing figures
- [x] French, Spanish, Dutch

## Next

1. **Last placed without Docker.** As soon as TeddyCloud reports placed figures itself
   ([teddycloud#634](https://github.com/toniebox-reverse-engineering/teddycloud/pull/634)), nothing has to read its log any more. Teddy
   Manager already listens; for that, TeddyCloud needs a release with this change.
2. **Native speakers for the translations**, and more languages.
3. **Templates** for Unraid, CasaOS and Portainer, and a Home Assistant add-on.
4. **A test on real phones with screen readers**, larger text sizes.

## Later

- A PIN per device, or signing in through TeddyCloud
- Toniebox 2, as soon as TeddyCloud supports it
- Statistics: what is listened to most

## Growing closer to TeddyCloud

Teddy Manager should not become a second TeddyCloud. The aim is that it needs less and less of its own:

1. **Link** – done: a small plugin adds Teddy Manager to TeddyCloud's menu. Next: tags managed here link back.
2. **Shared basics** – things that are useful for everybody go into TeddyCloud itself, as pull requests. Several already did.
3. **Shared data** – playlists and names in TeddyCloud's own storage (`/api/jsonStore`), so both show the same.
4. **Built in** – if the TeddyCloud team wants it, the phone view could become part of TeddyCloud's web interface. What would still be
   needed there: loudness, sleep mode and podcasts, which today run in Python.

## Decided against

- **Joining and splitting files in TeddyCloud's encoder** (`fileEncode`). Our own preparation is needed for loudness and sleep mode anyway
  and works with every version of TeddyCloud.
- Copying original tonies or passing on their content
- Access from the internet without a VPN
- An own cloud or accounts
