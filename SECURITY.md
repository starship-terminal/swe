# Security Policy

## Supported Versions

Only the current minor gets fixes. SWE is a single-binary CLI with no LTS
branch — upgrading is `pipx install --force git+https://github.com/starship-terminal/swe.git` (the PyPI name `swe` belongs to an unrelated project).

| Version | Supported          |
| ------- | ------------------ |
| 1.2.x   | :white_check_mark: |
| 1.1.x   | :x:                |
| 1.0.x   | :x:                |
| 0.2.x   | :x:                |
| 0.1.x   | :x:                |

## Reporting a Vulnerability

If you discover a security issue, please **do not** open a public GitHub issue
describing it.

Use GitHub's [private vulnerability reporting](https://github.com/starship-terminal/swe/security/advisories/new):
it opens a private draft advisory only maintainers can see.

Include, once you have somewhere private to send it:

- A description of the vulnerability
- Steps to reproduce
- Potential impact

We aim to acknowledge reports within 48 hours.

## Scope notes

SWE's whole job is reading and rewriting other tools' config files, several
of which hold credentials. The sensitive paths:

- `~/.swe/mcp.json` — the MCP hub. It stores credentials as `${NAME}`
  references rather than values, so the file itself is comparatively safe, but
  it still maps out every server you run.
- `~/.swe/secrets/mcp/.api_keys` — the values behind those `${NAME}`
  references, mode 600.
- `~/.swe/secrets/providers/.api_keys` — plain-text provider API keys,
  mode 600. `~/.api_keys` is a symlink to it once `swe init` has moved it. `swe
  providers` records metadata only and never reads the raw key into the
  registry.
- `secrets/` carries its own `.gitignore` of `*`, written by `swe init` and by
  the app before its first save, so git skips it whatever `~/.swe/.gitignore`
  says. The root `.gitignore` that `swe init` writes lists `secrets/` too.
- Harness MCP configs written by `swe mcp sync` contain *resolved* tokens and
  are mode 600 for that reason: every write takes the group and other bits
  off (a stricter mode such as 400 is kept), and a sync that finds a config
  up to date still tightens its mode. Review `--dry-run` output before
  syncing in a shared environment.
- `~/.swe/backups/` (mode 700) holds copies of files swe rewrote, harness MCP
  configs included; a backed-up file has no group or other bits.

`~/.config/swe` was the root before 0.2.7. A machine upgraded from it may still
have a copy of the old files; `swe init --migrate` moves them rather than
deleting them, so treat the leftovers as sensitive too.

SWE never commits any of this. This repository is the control plane (code);
`~/.swe` is the data plane (state) with its own git history, kept separate
precisely so machine credentials cannot land here by accident.
