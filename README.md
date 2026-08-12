# TUI Agent Supervisor

Keep long-running coding-agent conversations alive across client upgrades.

Package managers can replace an agent's executable while its TUI is still
running. The running process continues using the old version, and upgrading
usually means exiting the conversation, finding it again, and resuming it by
hand. TUI Agent Supervisor handles that handoff automatically.

It lets you keep launching agents with their normal commands:

```sh
codex
claude
grok
opencode
```

When an installed binary changes, the supervisor waits until the current turn
is finished, stops the old client, and resumes the exact session with the new
binary. It never replays positional prompts.

## Why use it?

- Upgrade agent clients without abandoning active conversations.
- Keep using the familiar agent commands and arguments.
- Avoid copying session IDs or running resume commands manually.
- Reload only between turns, never while an agent is working.
- Run without a daemon, service manager, or third-party Python packages.

## Supported clients

| Client | Command |
| --- | --- |
| OpenAI Codex CLI | `codex` |
| Claude Code | `claude` |
| Grok Build | `grok` |
| OpenCode | `opencode` |

The installer provides transparent wrappers for Bash, Zsh, and Fish. Other
Unix shells can invoke `tui-agent-supervisor AGENT` directly.

## Install

Requirements: a Unix-like system, Python 3.10 or newer, and at least one
supported agent already installed.

```sh
git clone https://github.com/zhentan/tui-agent-supervisor.git
cd tui-agent-supervisor
./install.py install
```

Open a new shell after installation. The installer adds managed functions to
`~/.bashrc` and `~/.zshrc`, and Fish autoload functions under
`${XDG_CONFIG_HOME:-~/.config}/fish/functions`.

Existing TUI processes cannot be adopted. Exit and relaunch each agent once;
future sessions started with the normal commands are supervised.

## Usage

Launch agents normally and pass arguments as usual:

```sh
codex --model gpt-5
claude --permission-mode plan
grok
opencode
```

See supervised sessions:

```sh
tui-agent-supervisor status
```

Use the explicit form from another shell or to bypass the installed wrappers:

```sh
tui-agent-supervisor codex --model gpt-5
```

## How it works

1. A shell function starts the supervisor, which launches the real agent.
2. The supervisor fingerprints the resolved executable and watches for changes.
3. Installed lifecycle hooks report the session ID and whether the agent is
   working or idle.
4. After an update, the supervisor waits for an idle event, terminates the old
   process, and invokes the client's resume command with the same session ID.

If the supervisor does not have both an idle event and a session ID, it does
not reload the client. Command-line options that remain meaningful after a
restart are retained; one-time prompts and file inputs are not replayed.

## Uninstall

```sh
./install.py uninstall
```

Uninstall removes only the managed shell functions, lifecycle hooks, command
symlink, and OpenCode plugin. It does not interrupt running processes or remove
unrelated shell and agent configuration.

## License

[MIT](LICENSE) © 2026 Zhen Tan
