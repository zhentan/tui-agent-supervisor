# TUI Agent Supervisor

Reloads installed coding-agent binaries without making you manually find and
resume the conversation. It supports the locally installed `codex`, `claude`,
`grok`, and `opencode` TUIs.

The supervisor waits for the client's lifecycle event to say the session is
idle. It then stops the old process and resumes the exact session ID on the new
binary. Positional prompts are never replayed.

```bash
./install.py install
source ~/.bash_aliases

tui-agent-supervisor status
./install.py uninstall
```

Existing agent processes are not adopted; restart them once after installation.
The supervisor uses Python's standard library and has no daemon or package
dependencies.
