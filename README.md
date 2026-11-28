# aglimits

Remaining Claude Code and Codex usage limits, 5-hour and weekly, in the [agterm](https://github.com/umputun/agterm) title bar.

```
Limits left                      cmd+shift+u
Claude    5h 70%    week 70%
Codex     5h 89%    week 37%
```

agterm's **Custom commands** title-bar button opens a popover that lists the custom commands from
`keymap.conf`. aglimits keeps three commands there, a title and one row per agent, and renames the
rows whenever the limits change. Clicking any row, or pressing `cmd+shift+u`, opens a panel over
the session with the reset time of each window. The panel closes by itself after 12 seconds.

The percentages are what is **left**. A row also shows its reset time (`↻ 13:50`) once 30% or less
of that limit is left.

agterm has no API for adding a title-bar button of your own, which is why the limits are shown as
command names. The same rows appear in the Custom Commands palette (`ctrl+shift+o`), and running
`aglimits` in a terminal prints them as a table.

## Requirements

- macOS and agterm with the Custom commands title-bar button (Settings ▸ Interface).
- Xcode Command Line Tools (`xcode-select --install`). The script runs on the system
  `/usr/bin/python3` and uses no third-party packages.
- Claude Code on a subscription plan, Codex CLI, or both. An agent used with an API key has no
  plan limits, so it gets no row.

Developed against agterm 0.44.1, Claude Code 2.1.332 and codex-cli 0.172.0.

## Install

```sh
git clone https://github.com/mcslayer/aglimits.git
cd aglimits
./aglimits install
```

Then turn on **Settings ▸ Interface ▸ Custom commands** in agterm and send one message in Claude
Code and one in Codex. The numbers appear after the first answer.

```sh
git pull && ./aglimits install   # update
./aglimits uninstall             # remove everything install added
```

## What install changes

`install` copies the script to `~/.config/agterm/aglimits/` and adds lines marked `# aglimits` to
three files. Each file is saved next to itself as `*.aglimits.bak` before the first change.

| File | What is added |
|---|---|
| `~/.config/agterm/keymap.conf` | The three popover commands, the first one bound to `cmd+shift+u`. |
| `~/.config/agterm/hooks.conf` | An `on status` hook that refreshes the numbers when an agent's status changes. |
| `~/.claude/settings.json` | A `statusLine` command. It prints nothing; it is there because the status line is the only place Claude Code hands out plan limits. |

Things to know before you install:

- The script runs by itself from then on: in every Claude Code session and on every agent status
  change in agterm. It is a single file, so read it first.
- aglimits rewrites its own lines in `keymap.conf` and reloads the keymap whenever a shown number
  changes. If you keep that file under version control, expect diffs.
- If Claude Code already has a status line, `settings.json` is left alone and `install` prints the
  line to add to your own status line script.
- The chord is the `CHORD` constant at the top of the script.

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
