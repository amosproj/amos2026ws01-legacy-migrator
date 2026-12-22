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
from migration_assistant.adapters.outbound.database.rules_loader import load_database_rules
from migration_assistant.adapters.outbound.database.sql_script_adapter import SqlScriptAdapter
from migration_assistant.adapters.outbound.database.syntax_parsers import (
    DotenvConfigParser,
    ExpatXmlConfigParser,
    JavaPropertiesConfigParser,
    PyYamlComposeParser,
    SqlglotJpqlQueryParser,
    SqlglotSqlQueryParser,
)
from migration_assistant.application.database_extractor import DatabaseAccessExtractor
from migration_assistant.domain.database import DatabaseRulesCatalog


def create_default_database_extractor(
    *,
    rules: DatabaseRulesCatalog | None = None,
) -> DatabaseAccessExtractor:
    """Create the default MVP DatabaseAccessExtractor wired with library-backed adapters."""
    catalog = rules or load_database_rules()
    sql_parser = SqlglotSqlQueryParser()
    jpql_parser = SqlglotJpqlQueryParser()
    properties_parser = JavaPropertiesConfigParser()
    env_parser = DotenvConfigParser()
    xml_parser = ExpatXmlConfigParser()
    compose_parser = PyYamlComposeParser()
    sql_script_adapter = SqlScriptAdapter(sql_parser=sql_parser)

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
            JpaAccessAdapter(
                sql_parser=sql_parser,
                jpql_parser=jpql_parser,
                xml_parser=xml_parser,
            ),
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
    "SqlglotJpqlQueryParser",
    "SqlglotSqlQueryParser",
    "create_default_database_extractor",
]
