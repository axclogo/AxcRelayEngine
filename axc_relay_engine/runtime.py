from copy import deepcopy

from pydantic import AwareDatetime, TypeAdapter, ValidationError

from axc_relay_engine.contracts import (
	Completion, Decision, Effect, Evidence, FormDecision, IntakePlan, MergeDecision, Outcome, Rejection, Target,
	TaskSpec, TimerCommand,
)
from axc_relay_engine.errors import InputContractError, PluginContractError

RETURNS = {
	'entry': str | None, 'eligibility': frozenset[str], 'guard': bool | Rejection, 'assign': str | Rejection,
	'form': FormDecision | Rejection, 'completion': Completion, 'outcome': Outcome,
	'stage_tasks': tuple[TaskSpec, ...], 'reopen': Target | None, 'timer': tuple[TimerCommand, ...],
	'order': AwareDatetime, 'effect': tuple[Effect, ...], 'intake': tuple[IntakePlan, ...], 'merge': MergeDecision,
}

class Calls:
	def __init__(self):
		self.evidence: list[Evidence] = []

	def invoke(self, plugin, call):
		self.check_host_data(plugin, call)
		snapshot = call.model_copy(deep=True)
		if snapshot.ctx is not None:
			data = {entry.key: snapshot.ctx.host_data[entry.key] for entry in plugin.host_data_schema}
			snapshot = snapshot.model_copy(update={"ctx": snapshot.ctx.model_copy(update={"host_data": data})})
		result = plugin.decide(snapshot)
		if not isinstance(result, Decision):
			raise PluginContractError(f'{plugin.name} must return Decision')
		try:
			value = TypeAdapter(RETURNS[plugin.slot]).validate_python(result.value, strict=True)
		except ValidationError as error:
			raise PluginContractError(f'{plugin.name}: {error}') from error
		self.evidence.append(Evidence(
			plugin=plugin.name, slot=plugin.slot, rule_ref=result.rule_ref,
			rule_snapshot=deepcopy(plugin.config.model_dump()),
		))
		return value

	@staticmethod
	def check_host_data(plugin, call):
		for requirement in plugin.host_data_schema:
			if call.ctx is None or requirement.key not in call.ctx.host_data:
				raise InputContractError(f'Missing host_data: {requirement.key}')
