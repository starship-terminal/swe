# The demo bundle

`swe-demo.tar.gz` is the web app as a folder of static files that runs with no
hub, so another site can show it, for example in an iframe at `/demos/swe/`.
It is the real app from `src/swe/webapp/static`, answered by the real hub's
own replies, recorded ahead of time. There is no second app to maintain: a
change to a page shows in the next bundle.

**Everything in it is invented.** The hub is recorded over a made-up home
folder: a person called Robin, three small repositories, about 240 sessions
over six months, and the skills, hooks, plugins and MCP servers of a small
team. The words are in [content.py](../tools/demo/content.py).

This is not [demo.md](demo.md), the script for the recorded walkthrough.

## Build it

```sh
python3 tools/demo/build.py          # writes build/demo/swe-demo.tar.gz
node tools/demo/check.mjs            # opens it in headless Chrome
```

Building needs Python 3.11, git and `du`. The check needs Node 22 and Chrome
(`CHROME` names one). Neither installs anything. The build packs what is
committed; `--draft` packs changes you are trying.

| Step | File | What it does |
|---|---|---|
| Sample | `sample.py` | Writes the invented home: Claude Code, Codex and OpenCode logs, the hub folder, the git repositories, the pinned repos and plan limits. Real `swe` commands do the rest (`harness discover`, `init`, `hooks sync`, `mcp sync`) |
| Record | `record.py` | Starts the real hub in process (`hub.py`), pairs one device and asks every GET the pages make. Stops on any answer that isn't a 200 or that names this machine |
| Pack | `bundle.py` | Copies the app, makes its addresses relative, adds the recording, `demo.js` and `demo.css`, writes `demo.json`, and refuses anything the contract forbids |
| Check | `check.mjs` | Serves the bundle from `/demos/swe/` with nothing beside it, frames it in a host page and opens every page and a chat at 1280 and 375 wide. `--shots=DIR` saves pictures, `--crawl` presses every button and lists what wasn't recorded |

## Keeping this machine out of it

The hub reads homes, processes and logins, so the build never trusts it to
look only where it is told. [guard.py](../tools/demo/guard.py) runs first in
the processes that write the sample and record the hub:

- The environment is built from nothing: `HOME` is a new folder under `/tmp`,
  and `PATH` holds only stand-ins and git. It refuses any other home.
- A file outside the sample, this checkout and Python's own folders reads as
  missing, whether it is opened, listed or looked up.
- There is no network but loopback, and no program but those on that `PATH`,
  so no keychain, `tailscale` or real `gh`. `gh.py` answers GitHub reads.
- The user, machine name and system are invented. The Compute page samples an
  invented `/proc`. Service status feeds all read operational, so the demo
  never claims a real company had an incident.

What it refused is in `guard.log` in the build's folder (`build.py --keep`
keeps it). The recorder then checks every answer for this machine's user, home
and name, and the paths read as `/home/robin`.

## In the page

`demo.js` loads before the app's scripts, which run unchanged.

- **Requests.** It replaces `fetch`. A GET is answered from `demo-api/`; one
  that wasn't recorded says so in the page and is named in the console
  (`[SWE demo] not recorded: ...`). A write is refused with "This is a demo, so
  nothing is changed or saved."
- **Clock.** The page runs at the time of the recording, in UTC, so "Today"
  and "3 min ago" stay true to the data however old the bundle is.
- **Storage.** Every key is kept under `demo:swe:`, apart from the host's own.
- **Policy.** A Content-Security-Policy in `index.html` lets the page load
  only from its own site. There is no service worker and no install manifest.
- A line at the top says the data is a sample.

Left out: the React session view (`/session/`, off by default), transcript
search, and MCP health checks, which need servers to start.

## Contract v1

The archive's root holds `index.html` and `demo.json` (`schema`, `id`, `name`,
`version`, `commit`, `builtAt`, `entry`, `icon`, `summary`, `sourceUrl`,
`license`). Every address is relative and every request stays in the folder.
At most 15 MB unpacked, 500 files and 5 MB a file. A host refuses some strings
as signs of a live backend or a service worker; `FORBIDDEN` in `bundle.py`
lists them. One matches Supabase's address, so the recorder drops Supabase's
row from the lists of services and providers.

## Recording more

Add the request to `Recorder.requests` in
[record.py](../tools/demo/record.py) and build again. `key_of` there and
`keyOf` in `demo.js` must name a request the same way;
`tests/test_demo_bundle.py` checks both.

A `demo-v*` tag builds the bundle and attaches it to that release
([demo.yml](../.github/workflows/demo.yml)). A published bundle is never
replaced, since hosts pin its checksum: a new build takes a new tag.
