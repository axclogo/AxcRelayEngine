from typing import Any, Literal

from pydantic import Field

from axc_relay_engine.contracts import Contract, Primitive

class PluginSpec(Contract):
	plugin: str
	config: dict[str, Any] = Field(default_factory=dict)

class Mounts(Contract):
	guards: list[PluginSpec] = Field(default_factory=list)
	timers: list[PluginSpec] = Field(default_factory=list)
	effects: list[PluginSpec] = Field(default_factory=list)

class QueueDefinition(Mounts):
	key: str
	kind: Literal['task', 'reopen'] = 'task'
	claim: Literal['pick_next', 'pick_any', 'assign_only']
	eligibility: PluginSpec
	order: PluginSpec
	assign: PluginSpec | None = None
	reopen: PluginSpec | None = None

class StageDefinition(Mounts):
	key: str
	name: str
	tasks: PluginSpec
	form: PluginSpec
	outcome: PluginSpec
	completion: PluginSpec | None = None

class ActionDefinition(Contract):
	primitive: Primitive
	outcome: str | None = None

class FlowDefinition(Mounts):
	flow_key: str
	name: str
	actions: dict[str, Primitive | ActionDefinition]
	outcomes: list[str]
	entry: PluginSpec
	merge: Literal['none'] | PluginSpec
	queues: list[QueueDefinition]
	stages: list[StageDefinition]
	sources: dict[str, PluginSpec] = Field(default_factory=dict)
