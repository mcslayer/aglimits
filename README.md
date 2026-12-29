# aglimits

Remaining Claude Code and Codex usage limits, 5-hour and weekly, in the [agterm](https://github.com/umputun/agterm) sidebar.

<img src="docs/panel.png" width="556" alt="The limits panel in a dark and in a light theme: a bar, the percentage left and the reset time for the 5-hour and weekly limits of Claude and Codex">

The table is a small page docked at the bottom of the sidebar, in the colors of your agterm theme.
The percentages are what is **left**, and the last column is when the limit resets. The
color of a limit runs from green at 100% through yellow at 50% to red at 0%. Hover a row for the full reset time.

The header's arrow folds the panel; right-click the header to close it. Running `aglimits` in a
terminal prints the same table.

## Requirements

- macOS and agterm with the `sidebar panel` command. `install` stops if yours has none.
- Xcode Command Line Tools (`xcode-select --install`). The script runs on the system
  `/usr/bin/python3` and uses no third-party packages.
- Claude Code on a subscription plan, Codex CLI, or both. An agent used with an API key has no
  plan limits, so it gets no row.

Developed against agterm 0.48.0, Claude Code 2.1.332 and codex-cli 0.172.0.

## Install

```sh
git clone https://github.com/mcslayer/aglimits.git
cd aglimits
./aglimits install
```

The panel opens in every agterm window. Send one message in Claude Code and one in Codex; the
numbers appear after the first answer.

```sh
git pull && ./aglimits install   # update
./aglimits uninstall             # close the panel and remove everything install added
~/.config/agterm/aglimits/aglimits panel   # open the panel again after closing it
```

Updating from the version that showed the limits in the title bar removes its `keymap.conf` lines
and the `cmd+shift+u` chord.

## What install changes

`install` copies the script to `~/.config/agterm/aglimits/`, writes the page next to it as
`panel.html`, and changes two files. Each is saved next to itself as `*.aglimits.bak` before the
first change; `uninstall` deletes that copy if the file is back to what it was.

| File | What is added |
|---|---|
| `~/.config/agterm/hooks.conf` | Two hooks, marked `# aglimits`: `on status` refreshes the numbers, `on session.created` opens the panel in new windows. |
| `~/.claude/settings.json` | A `statusLine` command. It prints nothing; it is there because the status line is the only place Claude Code hands out plan limits. |

Things to know before you install:

- The script runs by itself from then on: in every Claude Code session and on every agent status
  change in agterm. It is a single file, so read it first.
- The page is static HTML. It is opened without `--js` and without file access, and loads nothing.
- A window has room for one sidebar panel. If another page is already there, aglimits leaves it
  alone; `aglimits panel` replaces it. A panel you closed stays closed.
- The page is redrawn on agent activity, so after a quiet spell it can show a reset time that has
  already passed.
- If Claude Code already has a status line, `settings.json` is left alone and `install` prints the
  line to add to your own status line script.

## Where the numbers come from

Only local sources are read. aglimits uses no credentials and makes no network requests.

- **Claude Code** passes `rate_limits` to its status line command on stdin, and aglimits records
  them.
- **Codex** writes `rate_limits` into the `token_count` events of its session files under
  `~/.codex/sessions`, and aglimits reads the latest one. This format is not documented and may
  change with a Codex update.

The numbers are therefore as fresh as the last answer each agent received on this machine. Usage
from another device or from the web shows up after the next local answer. A window whose reset
time has passed is shown as 100%.

## Tests

```sh
/usr/bin/python3 -I tests/test_aglimits.py
```

## License

[MIT](LICENSE)
