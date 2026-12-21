"""Concrete outbound database syntax parsers and MVP framework adapters (#183)."""

from __future__ import annotations

from migration_assistant.adapters.outbound.database.compose_adapter import (
    DockerComposeDatastoreAdapter,
)
from migration_assistant.adapters.outbound.database.jpa_adapter import JpaAccessAdapter
from migration_assistant.adapters.outbound.database.liberty_adapter import (
    LibertyJpaBindingAdapter,
)
from migration_assistant.adapters.outbound.database.quarkus_adapter import (
    QuarkusDatasourceBindingAdapter,
    QuarkusPanacheAccessAdapter,
)
from migration_assistant.adapters.outbound.database.sql_script_adapter import SqlScriptAdapter
from migration_assistant.adapters.outbound.database.syntax_parsers import (
    DotenvConfigParser,
    ExpatXmlConfigParser,
    JavaPropertiesConfigParser,
    PyYamlComposeParser,
    SqlglotQueryParser,
)
from migration_assistant.application.database_extractor import DatabaseAccessExtractor
from migration_assistant.domain.database import DatabaseRulesCatalog, load_database_rules


def create_default_database_extractor(
    *,
    rules: DatabaseRulesCatalog | None = None,
) -> DatabaseAccessExtractor:
    """Create the default MVP DatabaseAccessExtractor wired with library-backed adapters."""
    catalog = rules or load_database_rules()
    query_parser = SqlglotQueryParser()
    properties_parser = JavaPropertiesConfigParser()
    env_parser = DotenvConfigParser()
    xml_parser = ExpatXmlConfigParser()
    compose_parser = PyYamlComposeParser()
    sql_script_adapter = SqlScriptAdapter(query_parser=query_parser)

    return DatabaseAccessExtractor(
        rules=catalog,
        properties_parser=properties_parser,
        env_parser=env_parser,
        compose_adapter=DockerComposeDatastoreAdapter(compose_parser=compose_parser),
        binding_adapters=(
            QuarkusDatasourceBindingAdapter(properties_parser=properties_parser),
            LibertyJpaBindingAdapter(xml_parser=xml_parser),
            sql_script_adapter,
        ),
        access_adapters=(
            JpaAccessAdapter(query_parser=query_parser, xml_parser=xml_parser),
            QuarkusPanacheAccessAdapter(xml_parser=xml_parser),
            sql_script_adapter,
        ),
    )


__all__ = [
    "DockerComposeDatastoreAdapter",
    "DotenvConfigParser",
    "ExpatXmlConfigParser",
    "JavaPropertiesConfigParser",
    "JpaAccessAdapter",
    "LibertyJpaBindingAdapter",
    "PyYamlComposeParser",
    "QuarkusDatasourceBindingAdapter",
    "QuarkusPanacheAccessAdapter",
    "SqlScriptAdapter",
    "SqlglotQueryParser",
    "create_default_database_extractor",
]
