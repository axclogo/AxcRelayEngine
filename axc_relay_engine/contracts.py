from collections.abc import Mapping
from datetime import timedelta
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Primitive = Literal['create', 'claim', 'assign', 'release', 'submit', 'move', 'close', 'reopen', 'timer_fire']
Slot = Literal[
	'intake', 'merge', 'entry', 'eligibility', 'guard', 'assign', 'form', 'completion', 'outcome',
	'stage_tasks', 'reopen', 'timer', 'order', 'effect',
]

class Contract(BaseModel):
	model_config = ConfigDict(extra='forbid', strict=True, frozen=True, revalidate_instances='always')

class Actor(Contract):
	key: str
	tags: frozenset[str] = frozenset()
	attributes: dict[str, Any] = Field(default_factory=dict)

class EngineContext(Contract):
	actor: Actor
	now: AwareDatetime
	host_data: Mapping[str, Any] = Field(default_factory=dict)
	ai_answers: Mapping[str, dict] = Field(default_factory=dict)

class Target(Contract):
	flow: str | None = None
	stage: str

class Outcome(Contract):
	primitive: Literal['stay', 'release', 'move', 'close']
	target: Target | None = None
	outcome: str | None = None

	@model_validator(mode='after')
	def check_arguments(self):
		if (self.primitive in ('move', 'reopen')) != (self.target is not None):
			raise ValueError('Only move and reopen require a target')
		if (self.primitive == 'close') != (self.outcome is not None):
			raise ValueError('Only close requires an outcome')
		return self

class TimerAction(Outcome):
	primitive: Primitive
	result_key: str | None = None
	form_values: dict[str, Any] = Field(default_factory=dict)

	@model_validator(mode='after')
	def check_submission(self):
		if (self.primitive == 'submit') != (self.result_key is not None):
			raise ValueError('Only submit requires a result_key')
		if self.primitive != 'submit' and self.form_values:
			raise ValueError('Only submit may include form_values')
		return self

class Timer(Contract):
	timer_key: str
	action: TimerAction
	due_at: AwareDatetime | None = None
	remaining: timedelta | None = None

	@model_validator(mode='after')
	def check_state(self):
		if (self.due_at is None) == (self.remaining is None):
			raise ValueError('A timer requires exactly one of due_at and remaining')
		return self

class Task(Contract):
	task_key: str
	queue_key: str
	status: Literal['waiting', 'owned', 'done', 'cancelled']
	owner: str | None = None
	enqueued_at: AwareDatetime
	priority: int = 0
	result_key: str | None = None
	form_values: dict[str, Any] = Field(default_factory=dict)
	timers: tuple[Timer, ...] = ()
	last_released_by: str | None = None
	last_released_at: AwareDatetime | None = None

class WorkItem(Contract):
	item_id: str
	flow_key: str
	stage_key: str
	status: Literal['open', 'closed']
	outcome: str | None = None
	closed_at: AwareDatetime | None = None
	attributes: dict[str, Any] = Field(default_factory=dict)
	counters: dict[str, int] = Field(default_factory=dict)
	tasks: tuple[Task, ...] = ()
	timers: tuple[Timer, ...] = ()

class Request(Contract):
	action: str
	item_id: str | None = None
	flow_key: str | None = None
	task_key: str | None = None
	target: Target | None = None
	outcome: str | None = None
	result_key: str | None = None
	form_values: dict[str, Any] = Field(default_factory=dict)
	attributes: dict[str, Any] = Field(default_factory=dict)
	timer_key: str | None = None
	due_at: AwareDatetime | None = None

class Action(Contract):
	primitive: Primitive
	display_action: str
	task_key: str | None = None
	target: Target | None = None
	recipient: str | None = None
	outcome: str | None = None
	result_key: str | None = None
	form_values: dict[str, Any] = Field(default_factory=dict)
	trigger: Literal['user', 'timer', 'derived'] = 'user'

class Rejection(Contract):
	plugin: str
	code: str
	reason: str
	details: dict[str, Any] = Field(default_factory=dict)

class NeedModel(Contract):
	request_id: str
	model: str
	prompt: str
	response_schema: dict[str, Any]

class ModelRequests(Contract):
	model_requests: tuple[NeedModel, ...]

class Decision(Contract):
	value: Any
	rule_ref: str | None = None
	ai_answers: dict[str, dict] = Field(default_factory=dict)

class Evidence(Contract):
	plugin: str
	slot: Slot
	rule_ref: str | None = None
	rule_snapshot: dict[str, Any]
	ai_answers: dict[str, dict] = Field(default_factory=dict)

class Record(Contract):
	item_id: str
	task_key: str | None
	primitive: str
	display_action: str
	from_flow: str | None
	to_flow: str
	from_stage: str | None
	to_stage: str
	from_status: str | None
	to_status: str
	from_task_status: str | None
	to_task_status: str | None
	from_owner: str | None
	to_owner: str | None
	outcome: str | None
	trigger: Literal['user', 'timer', 'derived']
	form_values: dict[str, Any]
	result_key: str | None
	decided_by: tuple[Evidence, ...]
	at: AwareDatetime

class TimerCommand(Contract):
	operation: Literal['set', 'pause', 'resume', 'cancel']
	timer_key: str
	task_key: str | None = None
	due_at: AwareDatetime | None = None
	action: TimerAction | None = None

class Effect(Contract):
	kind: str
	payload: dict[str, Any]

class Candidate(Contract):
	kind: Literal['task', 'reopen']
	item_id: str
	task_key: str | None
	queue_key: str
	rank: AwareDatetime
	eligibility_tags: frozenset[str]

class PickCandidate(Contract):
	candidate: Candidate
	item: WorkItem

class ItemPatch(Contract):
	item: WorkItem

class ActionResult(Contract):
	decision: Literal['accepted', 'rejected', 'pending']
	rejection: Rejection | None = None
	patch: ItemPatch | None = None
	records: tuple[Record, ...] = ()
	timers: tuple[TimerCommand, ...] = ()
	effects: tuple[Effect, ...] = ()
	candidates: tuple[Candidate, ...] = ()
	model_requests: tuple[NeedModel, ...] = ()

	@model_validator(mode='after')
	def check_decision(self):
		changes = self.patch or self.records or self.timers or self.effects or self.candidates
		if self.decision != 'accepted' and changes:
			raise ValueError('Rejected and pending results cannot contain changes')
		if (self.decision == 'pending') != bool(self.model_requests):
			raise ValueError('Only pending results require model requests')
		if (self.decision == 'rejected') != (self.rejection is not None):
			raise ValueError('Only rejected results require a rejection')
		return self

class TaskSpec(Contract):
	queue: str
	priority: int = 0

class FormDecision(Contract):
	result_key: str
	form_values: dict[str, Any]

class Completion(Contract):
	complete: bool
	result_key: str | None = None

class HostData(Contract):
	key: str
	subject: Literal['actor', 'item', 'candidate']
	data_schema: dict[str, Any] = Field(alias="schema")

class IntakePlan(Contract):
	item_id: str
	flow_key: str
	attributes: dict[str, Any]
	identity_keys: tuple[str, ...] = ()

class MergeDecision(Contract):
	decision: Literal['create', 'attach', 'conflict', 'reject']
	item_id: str | None = None
	rejection: Rejection | None = None

	@model_validator(mode='after')
	def check_attach(self):
		if (self.decision == 'attach') != (self.item_id is not None):
			raise ValueError('Only attach requires an item_id')
		if (self.decision in ('conflict', 'reject')) != (self.rejection is not None):
			raise ValueError('Conflict and reject require a rejection reason')
		return self

class EntryMatch(Contract):
	flow_key: str
	stage_key: str

class PluginCall(Contract):
	item: WorkItem | None = None
	before: WorkItem | None = None
	task: Task | None = None
	action: Action | None = None
	ctx: EngineContext | None = None
	data: Any = None
	records: tuple[Record, ...] = ()
