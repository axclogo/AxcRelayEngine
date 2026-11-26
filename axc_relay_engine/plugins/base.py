from typing import ClassVar

from pydantic import BaseModel

from axc_relay_engine.contracts import Contract, HostData, PluginCall, Slot, Target

class Plugin:
	name: ClassVar[str]
	slot: ClassVar[Slot]
	config_schema: ClassVar[type[BaseModel]]
	host_data_schema: ClassVar[tuple[HostData, ...]] = ()
	dependencies: ClassVar[tuple[str, ...]] = ()
	multiple_tasks: ClassVar[bool] = False
	# 可在模板阶段判断的 guard。 / Guards that can decide without a complete action.
	accepts_partial: ClassVar[bool] = False

	def __init__(self, config):
		self.config = config

	@property
	def uses_model(self) -> bool:
		return False

	def targets(self) -> tuple[Target, ...]:
		return ()

	def queues(self) -> tuple[str, ...]:
		return ()

	def outcomes(self) -> tuple[str, ...]:
		return ()

	def results(self) -> tuple[str, ...]:
		return ()

	def timer_keys(self) -> tuple[str, ...]:
		return ()

	def followups(self) -> tuple[str, ...]:
		return ()

	def decide(self, call: PluginCall):
		raise NotImplementedError

class EmptyConfig(Contract):
	pass
