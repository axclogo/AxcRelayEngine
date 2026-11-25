from copy import deepcopy
from importlib.util import find_spec

from pydantic import BaseModel, ValidationError

from axc_relay_engine.errors import FlowConfigError
from axc_relay_engine.plugins.base import Plugin

class PluginRegistry:
	def __init__(self):
		self._plugins: dict[str, type[Plugin]] = {}

	def register(self, plugin: type[Plugin]):
		if not issubclass(plugin, Plugin) or not plugin.name or plugin.name in self._plugins:
			raise FlowConfigError(f'Invalid or duplicate plugin: {plugin}')
		if not hasattr(plugin, 'config_schema') or not issubclass(plugin.config_schema, BaseModel):
			raise FlowConfigError(f'{plugin.name} must declare config_schema')
		config = plugin.config_schema.model_config
		root = plugin.config_schema.__pydantic_root_model__
		if not config.get('strict') or (not root and config.get('extra') != 'forbid'):
			raise FlowConfigError('Plugin schemas must be strict and forbid extra fields')
		self._plugins[plugin.name] = plugin

	def register_many(self, plugins):
		for plugin in plugins:
			self.register(plugin)

	def bind(self, spec, slot):
		if spec.plugin not in self._plugins:
			raise FlowConfigError(f'Plugin is not registered: {spec.plugin}')
		plugin = self._plugins[spec.plugin]
		if plugin.slot != slot:
			raise FlowConfigError(f'{plugin.name} belongs to {plugin.slot}, not {slot}')
		for dependency in plugin.dependencies:
			if find_spec(dependency) is None:
				raise FlowConfigError(f'Missing dependency: {dependency}')
		try:
			config = plugin.config_schema.model_validate(deepcopy(spec.config), strict=True)
		except ValidationError as error:
			raise FlowConfigError(f'{plugin.name}: {error}') from error
		instance = plugin(config)
		if slot == 'guard' and instance.uses_model:
			raise FlowConfigError(f'guard cannot use models: {plugin.name}')
		return instance

	def list_plugin_config_schemas(self):
		return {name: plugin.config_schema.model_json_schema() for name, plugin in self._plugins.items()}
