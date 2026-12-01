# skill-modules

Open-source **Skill Modules** for [`aeckit-cli`](https://github.com/aeckit/aeckit-cli) backed by pure building-code logic from [`aeclib`](https://github.com/aeclib/aeclib).

Each skill module provides:
- A declarative `SkillModule` workflow (fields, validation, step graph, resolvers, and computations).
- A co-located `SKILL.md` playbook so AI agents can drive the module via `aeckit module <name> init|next|set|trace --json`.
- Full human terminal usability via `aeckit module <name> wizard` and `aeckit module <name> trace`.

## Local Development Installation

```bash
pip install -e /path/to/aeclib
pip install -e /path/to/aeckit-cli
pip install -e .
```

## Usage

```bash
# List installed skill modules
aeckit module list

# Interactive human wizard
aeckit module wind-criteria wizard

# Agent / scriptable JSON flow
aeckit module wind-criteria init --json
aeckit module wind-criteria next --json
aeckit module wind-criteria set --patch '{"location": "Renton, WA"}' --json
aeckit module wind-criteria trace --json

# Sync module SKILL.md files to your AI agent
aeckit skills sync --target gemini
```

## License

MIT License — see [LICENSE](LICENSE).
