# Security policy

Tesseract gives AI agents read and write access to a personal Obsidian vault,
and its sync recipe runs a server that holds a copy of that vault. A bug
here can expose someone's notes, so please report it privately.

## Reporting a problem privately

Use GitHub's private vulnerability reporting: open the repository's
**Security** tab and choose **Report a vulnerability**. Only the maintainers
see the report.

If that button is missing, open a public issue titled
`Security contact request` with no details at all, and a maintainer will
reply with a private channel.

Report privately when you find, for example:

- a way for an agent or a note's content to read or write outside what the
  README describes (dot-folders, files outside the vault, plugin code);
- a plugin, image or dependency that does not match its pin or lock;
- a weakness in the sync recipe in `server/`;
- personal data in this repository, its history, issues or releases. Do not
  quote the data in a public issue: that copies it to another public place.

## What to leave out of any public issue

Bug reports are public. Before you paste an error, log or screenshot, remove:

- absolute paths, which carry your user name (`C:\Users\alex\...`,
  `/home/alex/...`) and your vault's location;
- note titles, folder names and note text;
- server hostnames, Setup URIs and QR codes, LiveSync settings
  (`.obsidian/plugins/obsidian-livesync/data.json`), `.env` files and
  `~/.claude.json`;
- any password, passphrase, token or key.

Replace them with placeholders such as `<vault>/Notes/<title>.md`.

## Supported versions

Fixes go to the `main` branch and the next release.
