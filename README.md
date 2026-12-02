# AxcRelayEngine

English | [简体中文](README.zh-CN.md)

Pure-computation, plugin-driven work-item relay engine. Mechanisms belong to the engine, policies to plugins, and storage, transactions and external calls to the host.

Project principle: **code is liability, functionality is value. Simple, stable, hard to misuse.** No state-machine framework, internal message queue, background scheduler, or business version fields.

Current status: nine primitives, fixed execution order, multi-task completion, invariants, records, timers, flow loading, candidate projection, claiming, rescue and intake. Fourteen preset plugins are included; the four condition plugins call AxcEval 0.4.0 `matches` directly. The plugin scope of stages 1 and 2 is complete.

Processors, approval-based transfers and freezing are designed but not implemented. New items initialize release/reopen counters to zero; existing snapshots are never backfilled. See [delivery notes](docs/DELIVERY.md) for reviewed scope and unresolved items; passing existing tests does not establish acceptance of the complete design.

## Run

Python 3.11+, uv only:

```sh
uv sync
uv run python -m unittest discover -v
uv run python -m examples.minimal
uv run python -m examples.scrm
```

The project currently runs from the repository and produces no release artifact. Direct dependencies are pydantic and `axc_eval` 0.4.0. AxcEval is pinned per platform from GitHub Release wheels (macOS arm64, Linux x86_64/aarch64) and is not published on PyPI.

## Use

```python
from axc_relay_engine import Engine, PluginRegistry, PRESET_PLUGINS

registry = PluginRegistry()
registry.register_many(PRESET_PLUGINS)
registry.register(MyEntryPlugin)
flows = Engine(registry).load_flows([flow_dict])
result = flows.act(item, request, ctx)
```

Runnable examples: [examples/minimal.py](examples/minimal.py) uses a host fixed entry; [examples/scrm.py](examples/scrm.py) uses real AxcEval conditions and the full SCRM relay flow.

- `accepted`: the host persists `result.patch.item`, records, timer commands, effects and the new candidate set in its transaction.
- `rejected`: a business rejection; read `rejection`; there is no committable change.

The engine does not own work items stored in a database. `pick_next` takes `PickCandidate(candidate=..., item=...)`; eligibility is rechecked during execution. Candidate output is the complete current set for that work item; the host replaces the old index entry and removes it when the set is empty.

## Preset plugins

Implemented: `tag_eligibility`, `holding_limit`, `release_cooldown`, `schema_form`, `result_map`, `single_task`, `follow_deadline`, `fifo`, `priority_aging`, `emit_events`, `condition_entry`, `condition_outcome`, `condition_reopen`, `actor_condition`.

All four condition plugins evaluate their `rule` with AxcEval `matches`. AxcEval 0.4.0 removed the AI decision API, so the engine has no model pending flow. See [docs/API.md](docs/API.md) for catalogs, field sources and rejection semantics.

## Docs

- [Design contract](AxcRelayEngine.md)
- [AI development notes](AGENTS.md)
- [Engineering rules](ENGINE_DEVELOPMENT_RULES.md)
- [Public API and host integration](docs/API.md)
- [Delivery notes, commits and remaining items](docs/DELIVERY.md)
- [简体中文 README](README.zh-CN.md)

## License

Apache-2.0, see [LICENSE](LICENSE).
