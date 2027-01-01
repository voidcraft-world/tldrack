"""The bridge's entry module. The contract: owned by plugins/README.md — see the note there."""

from code_map.plugin import PLUGIN_NAME as PLUGIN_NAME
from code_map.plugin import CodeMapPlugin


def create_plugin(context):
    return CodeMapPlugin(context)
