from copy import deepcopy

from pydantic import AwareDatetime, TypeAdapter, ValidationError

from axc_relay_engine.contracts import (
	Completion, Decision, Effect, Evidence, FormDecision, IntakePlan, MergeDecision, ModelRequests,
	NeedModel, Outcome, Rejection, Target, TaskSpec, TimerCommand,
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
		self.requests: dict[str, NeedModel] = {}
		self.evidence: list[Evidence] = []

	def invoke(self, plugin, call):
		self.check_host_data(plugin, call)
		if plugin.uses_model and call.ctx is None:
			raise InputContractError('Model decisions require EngineContext with ai_answers')
		snapshot = call.model_copy(deep=True)
		if snapshot.ctx is not None:
			data = {entry.key: snapshot.ctx.host_data[entry.key] for entry in plugin.host_data_schema}
			snapshot = snapshot.model_copy(update={"ctx": snapshot.ctx.model_copy(update={"host_data": data})})
		result = plugin.decide(snapshot)
		if isinstance(result, (NeedModel, ModelRequests)):
			self.collect(plugin, result)
			return None
		if not isinstance(result, Decision):
			raise PluginContractError(f'{plugin.name} must return Decision or NeedModel')
		try:
			value = TypeAdapter(RETURNS[plugin.slot]).validate_python(result.value, strict=True)
		except ValidationError as error:
			raise PluginContractError(f'{plugin.name}: {error}') from error
		self.check_answers(plugin, call, result)
		self.evidence.append(Evidence(
			plugin=plugin.name, slot=plugin.slot, rule_ref=result.rule_ref,
			rule_snapshot=deepcopy(plugin.config.model_dump()), ai_answers=deepcopy(result.ai_answers),
		))
		return value

	def collect(self, plugin, result):
		if not plugin.uses_model:
			raise PluginContractError(f'{plugin.name} returned NeedModel without uses_model')
		requests = (result,) if isinstance(result, NeedModel) else result.model_requests
		if not requests:
			raise PluginContractError('NeedModel cannot be empty')
		for request in requests:
			if request.request_id in self.requests and self.requests[request.request_id] != request:
				raise PluginContractError(f'Conflicting model request: {request.request_id}')
			self.requests[request.request_id] = request

	@staticmethod
	def check_answers(plugin, call, result):
		if result.ai_answers and not plugin.uses_model:
			raise PluginContractError('A plugin using AI answers must declare uses_model')
		for key, answer in result.ai_answers.items():
			if call.ctx is None or key not in call.ctx.ai_answers or call.ctx.ai_answers[key] != answer:
				raise PluginContractError(f'{plugin.name} reported an answer not supplied by the host')

	@staticmethod
	def check_host_data(plugin, call):
		for requirement in plugin.host_data_schema:
			if call.ctx is None or requirement.key not in call.ctx.host_data:
				raise InputContractError(f'Missing host_data: {requirement.key}')

	def pending(self):
		return ModelRequests(model_requests=tuple(self.requests.values()))
