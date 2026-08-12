# TUI Agent Supervisor

Reloads installed coding-agent binaries without making you manually find and
resume the conversation. It supports the locally installed `codex`, `claude`,
`grok`, and `opencode` TUIs.

The supervisor waits for the client's lifecycle event to say the session is
idle. It then stops the old process and resumes the exact session ID on the new
binary. Positional prompts are never replayed.

```sh
./install.py install
tui-agent-supervisor status
./install.py uninstall
```

The installer adds wrappers for Bash (`~/.bashrc`), Zsh (`~/.zshrc`), and Fish
(autoloaded functions under `~/.config/fish/functions`). Open a new shell after
installing. Other shells can use the supervisor directly:

```sh
tui-agent-supervisor codex
tui-agent-supervisor claude
tui-agent-supervisor grok
tui-agent-supervisor opencode
```

Existing agent processes are not adopted; restart them once after installation.
The supervisor uses Python's standard library and has no daemon or package
dependencies. It targets Unix-like systems with Python 3.10 or newer.
