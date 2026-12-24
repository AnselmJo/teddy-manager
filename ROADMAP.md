# Roadmap

What comes next, most important first. No dates, this is a hobby project. Vote with a thumbs-up on the
[issues](https://github.com/AnselmJo/teddy-manager/issues) or open a new one.

## Now: easy to install, safe to run (0.2.0)

- [x] Security review and hardening
- [x] Installer that finds an existing TeddyCloud, start page with a setup check
- [x] Automatic test against TeddyCloud's release and `develop` branch

## Next

1. **Update from the app.** One tap instead of the command line, with the backup and rollback `update.sh` already has.
2. **Use what TeddyCloud can do now** instead of our own detours:
   - tag events ([teddycloud#634](https://github.com/toniebox-reverse-engineering/teddycloud/pull/634)) for “last placed” and for
     learning tags, so the log service and the Docker socket are no longer needed
   - joining and splitting in `fileEncode`, so fewer files have to be prepared and cached
3. **Bring your TeddyCloud library along.** Adopt existing tags and TAFs in the app; today this is a command (`app.importer`).
4. **More languages.** The texts are in one file, `static/i18n.js`. French, Dutch and Spanish would help most; translators welcome.
5. **Restore a backup in the app**, for moving to another device.

## Later

- Templates for Unraid, CasaOS, Portainer and a Home Assistant add-on
- A PIN per device, or signing in through TeddyCloud
- Accessibility check with screen readers, larger text sizes
- Tonie boxes of the second generation, as soon as TeddyCloud supports them

## Growing closer to TeddyCloud

Teddy Manager should not become a second TeddyCloud. The aim is that it needs less and less of its own:

1. **Link** – TeddyCloud's web interface can show plugins. A small plugin could open Teddy Manager from the menu, and tags managed
   here could link back.
2. **Shared basics** – things that are useful for everybody go into TeddyCloud itself, as pull requests. Several already did.
3. **Shared data** – playlists and names in TeddyCloud's own storage (`/api/jsonStore`), so both show the same.
4. **Built in** – if the TeddyCloud team wants it, the phone view could become part of TeddyCloud's web interface. What would still be
   needed there: loudness, sleep mode and podcasts, which today run in Python.

## Not planned

- Copying original tonies or passing on their content
- Access from the internet without a VPN
- An own cloud or accounts
