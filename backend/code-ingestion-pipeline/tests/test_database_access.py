"""Automated tests for Research 3c database mappings, queries, classification, and resolution."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from typing import Any

from migration_assistant.adapters.outbound.database_access import extract_database_access
from migration_assistant.adapters.outbound.relationship_handoff import read_relationship_handoff
from shared_contracts.records import SymbolObservationFact
from shared_contracts.schema import validate_project_contract
from shared_contracts.source_span import SourceSpan

CATALOG_FIXTURE_DIR = (
    Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "catalog-step-06-handoff"
)
SHA_MONOLITH_05 = "fc150cc" + "0" * 33
SHA_MONOLITH_06 = "73ab85c" + "0" * 33
SHA_DB2_06 = "129ed26" + "0" * 33
SHA_FRONTEND_06 = "3b8b20d" + "0" * 33
SHA_UMBRELLA_06 = "5387027197169716dc6f7d2f00532f9518c7d10f"


def _source(
    repo_id: str,
    commit_sha: str,
    path: str,
    content: str,
    language: str | None = None,
) -> dict[str, Any]:
    if language is None:
        suffix = Path(path).suffix.lower()
        language = {
            ".java": "java",
            ".xml": "xml",
            ".properties": "properties",
            ".env": "env",
            ".sql": "sql",
            ".yml": "yaml",
            ".yaml": "yaml",
            ".sh": "shell",
        }.get(suffix, "dockerfile" if Path(path).name.startswith("Dockerfile") else "text")
    return {
        "repoId": repo_id,
        "commitSha": commit_sha,
        "path": path,
        "language": language,
        "content": content,
    }


def _symbol(
    snapshot_id: str,
    repo_id: str,
    commit_sha: str,
    path: str,
    kind: str,
    name: str,
    start_line: int,
    end_line: int,
) -> SymbolObservationFact:
    obs_id = sha256(f"{repo_id}:{path}:{kind}:{name}:{start_line}".encode()).hexdigest()
    rec_id = sha256(f"{snapshot_id}:{obs_id}".encode()).hexdigest()
    return SymbolObservationFact(
        schema_version="1.0.0",
        record_type="SymbolObservation",
        record_id=rec_id,
        snapshot_id=snapshot_id,
        observation_id=obs_id,
        kind=kind,
        name=name,
        qualified_name=f"{path}::{name}",
        repo_id=repo_id,
        source_span=SourceSpan(
            repo_id=repo_id,
            commit_sha=commit_sha,
            path=path,
            start_line=start_line,
            end_line=end_line,
        ),
    )


def build_step_06_monolith_and_db2_fixture(snapshot_id: str = "s" * 64):
    """Build representative step-06 monolith, db2, frontend-dojo, and compose sources + symbols."""
    persistence_xml = """<?xml version="1.0" encoding="UTF-8"?>
<persistence version="2.2"
    xmlns="http://xmlns.jcp.org/xml/ns/persistence">
    <persistence-unit name="jpa-unit" transaction-type="JTA">
        <jta-data-source>jdbc/orderds</jta-data-source>
        <properties>
            <property name="eclipselink.ddl-generation" value="none"/>
        </properties>
    </persistence-unit>
</persistence>
"""
    # Active block is the second one; first block is commented out (Research 3c trap!).
    server_xml = """<?xml version="1.0" encoding="UTF-8"?>
<server description="monolith server">
    <httpEndpoint id="defaultHttpEndpoint" httpPort="9088"/>
    <!--
    <dataSource id="CommentedOutDS" jndiName="jdbc/orderds">
        <properties.db2.jcc
            serverName="wrong-commented-host" portNumber="50000" databaseName="WRONGDB"/>
    </dataSource>
    -->
    <dataSource id="DefaultDataSource" jndiName="jdbc/orderds">
        <jdbcDriver libraryRef="DB2JCCLib"/>
        <properties.db2.jcc serverName="storefront-db2" portNumber="50000" databaseName="ORDERDB"/>
    </dataSource>
</server>
"""
    abstract_customer_java = """package org.pwte.example.domain;

import javax.persistence.Entity;
import javax.persistence.Inheritance;
import javax.persistence.InheritanceType;
import javax.persistence.OneToMany;
import javax.persistence.Table;
import java.util.Collection;

@Entity
@Table(name = "CUSTOMER")
@Inheritance(strategy = InheritanceType.SINGLE_TABLE)
public abstract class AbstractCustomer {
    @OneToMany(mappedBy = "customer")
    private Collection<Order> orders;

    public Collection<Order> getOrders() {
        return orders;
    }
}
"""
    residential_customer_java = """package org.pwte.example.domain;

import javax.persistence.DiscriminatorValue;
import javax.persistence.Entity;

@Entity
@DiscriminatorValue("RESIDENTIAL")
public class ResidentialCustomer extends AbstractCustomer {
}
"""
    address_embeddable_java = """package org.pwte.example.domain;

import javax.persistence.Embeddable;

@Embeddable
public class Address {
    private String city;
}
"""
    category_java = """package org.pwte.example.domain;

import javax.persistence.Entity;
import javax.persistence.JoinColumn;
import javax.persistence.JoinTable;
import javax.persistence.ManyToMany;
import javax.persistence.NamedQuery;
import java.util.Collection;

@Entity
@NamedQuery(name = "category.unused", query = "SELECT c FROM Category c")
public class Category {
    @ManyToMany
    @JoinTable(
        name = "PROD_CAT",
        joinColumns = @JoinColumn(name = "CAT_ID"),
        inverseJoinColumns = @JoinColumn(name = "PRODUCT_ID")
    )
    private Collection<Product> products;
}
"""
    product_java = """package org.pwte.example.domain;

import javax.persistence.Entity;
import javax.persistence.JoinColumn;
import javax.persistence.JoinTable;
import javax.persistence.ManyToMany;
import java.math.BigDecimal;
import java.util.Collection;

@Entity
public class Product {
    private int productId;
    private BigDecimal price;

    @ManyToMany
    @JoinTable(
        name = "PROD_CAT",
        joinColumns = @JoinColumn(name = "PRODUCT_ID"),
        inverseJoinColumns = @JoinColumn(name = "CAT_ID")
    )
    private Collection<Category> categories;

    public BigDecimal getPrice() {
        return price;
    }
}
"""
    order_java = """package org.pwte.example.domain;

import javax.persistence.Entity;
import javax.persistence.OneToMany;
import javax.persistence.Table;
import java.util.Collection;

@Entity
@Table(name = "ORDERS")
public class Order {
    @OneToMany(mappedBy = "order")
    private Collection<LineItem> lineItems;

    public Collection<LineItem> getLineItems() {
        return lineItems;
    }
}
"""
    line_item_java = """package org.pwte.example.domain;

import javax.persistence.Entity;
import javax.persistence.ManyToOne;
import javax.persistence.Table;
import java.math.BigDecimal;

@Entity
@Table(name = "LINE_ITEM")
public class LineItem {
    @ManyToOne
    private Product product;
    private BigDecimal priceCurrent;

    public void setPriceCurrent(BigDecimal priceCurrent) {
        this.priceCurrent = priceCurrent;
    }
}
"""
    customer_order_service_java = """package org.pwte.example.service;

import org.pwte.example.domain.AbstractCustomer;
import org.pwte.example.domain.LineItem;
import org.pwte.example.domain.Order;
import org.pwte.example.domain.Product;
import javax.enterprise.context.ApplicationScoped;
import javax.persistence.EntityManager;
import javax.persistence.PersistenceContext;
import javax.transaction.Transactional;
import java.math.BigDecimal;

@ApplicationScoped
public class CustomerOrderServicesImpl {
    @PersistenceContext
    protected EntityManager em;

    @Transactional
    public void updateLineItem(String productId, String newPrice) {
        AbstractCustomer customer = loadCustomer();
        for (Order order : customer.getOrders()) {
            for (LineItem item : order.getLineItems()) {
                item.setPriceCurrent(new BigDecimal(newPrice));
            }
        }
    }

    @Transactional
    public LineItem addLineItem(int productId, int quantity) {
        Product product = loadProduct(productId);
        LineItem item = new LineItem();
        item.setPriceCurrent(product.getPrice());
        em.persist(item);
        return item;
    }

    public Product loadProduct(int productId) {
        return em.find(Product.class, productId);
    }

    public AbstractCustomer loadCustomer() {
        return em.find(AbstractCustomer.class, "rbarcia");
    }
}
"""
    create_order_db_sql = """CONNECT TO ORDERDB;

CREATE TABLE CUSTOMER (
    CUSTOMER_ID VARCHAR(32) NOT NULL PRIMARY KEY
);
CREATE TABLE CATEGORY (
    CAT_ID INTEGER NOT NULL PRIMARY KEY
);
CREATE TABLE PRODUCT (
    PRODUCT_ID INTEGER NOT NULL PRIMARY KEY,
    PRICE DECIMAL(14,2)
);
CREATE TABLE PROD_CAT (
    CAT_ID INTEGER NOT NULL,
    PRODUCT_ID INTEGER NOT NULL
);
CREATE TABLE ORDERS (
    ORDER_ID INTEGER NOT NULL PRIMARY KEY
);
CREATE TABLE LINE_ITEM (
    ORDER_ID INTEGER NOT NULL,
    PRODUCT_ID INTEGER NOT NULL,
    PRICE_CURRENT DECIMAL(14,2)
    -- ALTER TABLE LINE_ITEM ADD CONSTRAINT ORDER_FOREIGN2 FOREIGN KEY (ORDER_ID) REFERENCES ORDERS
);
/* Unused legacy table in Db2 */
CREATE TABLE FAVORITES (
    FAV_ID INTEGER NOT NULL PRIMARY KEY
);
"""
    db2_dockerfile = """FROM ibmcom/db2:11.5.5.0
ENV DBNAME=ORDERDB
COPY createOrderDB.sql /var/custom/createOrderDB.sql
"""
    # Leftover frozen JPA files inside frontend-dojo with NO <dataSource> in frontend's server.xml!
    frontend_server_xml = """<?xml version="1.0" encoding="UTF-8"?>
<server description="dojo static ui">
    <httpEndpoint id="defaultHttpEndpoint" httpPort="9080"/>
</server>
"""
    frontend_leftover_persistence = """<?xml version="1.0" encoding="UTF-8"?>
<persistence version="2.0" xmlns="http://java.sun.com/xml/ns/persistence">
    <persistence-unit name="CustomerOrderServices">
        <jta-data-source>jdbc/orderds</jta-data-source>
    </persistence-unit>
</persistence>
"""
    frontend_leftover_sql = """CREATE TABLE PRODUCT (PRODUCT_ID INTEGER NOT NULL);
"""
    compose_db2_yml = """version: '3'
services:
  storefront-db2:
    image: storefront-db2
    container_name: storefront-db2
    ports:
      - "50000:50000"
    environment:
      - DBNAME=orderdb
"""

    sources = [
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/resources/META-INF/persistence.xml",
            persistence_xml,
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/liberty/config/server.xml",
            server_xml,
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/domain/AbstractCustomer.java",
            abstract_customer_java,
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/domain/ResidentialCustomer.java",
            residential_customer_java,
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/domain/Address.java",
            address_embeddable_java,
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/domain/Category.java",
            category_java,
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/domain/Product.java",
            product_java,
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/domain/Order.java",
            order_java,
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/domain/LineItem.java",
            line_item_java,
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/service/CustomerOrderServicesImpl.java",
            customer_order_service_java,
        ),
        _source("legacy-example-db2", SHA_DB2_06, "Dockerfile", db2_dockerfile),
        _source("legacy-example-db2", SHA_DB2_06, "createOrderDB.sql", create_order_db_sql),
        _source(
            "legacy-example-frontend-dojo",
            SHA_FRONTEND_06,
            "liberty/server.xml",
            frontend_server_xml,
        ),
        _source(
            "legacy-example-frontend-dojo",
            SHA_FRONTEND_06,
            "CustomerOrderServices/ejbModule/META-INF/persistence.xml",
            frontend_leftover_persistence,
        ),
        _source(
            "legacy-example-frontend-dojo",
            SHA_FRONTEND_06,
            "Common/createOrderDB.sql",
            frontend_leftover_sql,
        ),
        _source(
            "legacy-example-stages",
            SHA_UMBRELLA_06,
            "scripts-docker/docker-compose-monolith-db2.yml",
            compose_db2_yml,
        ),
    ]

    symbols = [
        _symbol(
            snapshot_id,
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/domain/Product.java",
            "class",
            "Product",
            9,
            26,
        ),
        _symbol(
            snapshot_id,
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/domain/Category.java",
            "class",
            "Category",
            10,
            21,
        ),
        _symbol(
            snapshot_id,
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/domain/LineItem.java",
            "class",
            "LineItem",
            8,
            19,
        ),
        _symbol(
            snapshot_id,
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/service/CustomerOrderServicesImpl.java",
            "class",
            "CustomerOrderServicesImpl",
            13,
            46,
        ),
        _symbol(
            snapshot_id,
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/service/CustomerOrderServicesImpl.java",
            "method",
            ".updateLineItem()",
            18,
            26,
        ),
        _symbol(
            snapshot_id,
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/service/CustomerOrderServicesImpl.java",
            "method",
            ".addLineItem()",
            28,
            35,
        ),
        _symbol(
            snapshot_id,
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/service/CustomerOrderServicesImpl.java",
            "method",
            ".loadProduct()",
            37,
            39,
        ),
        _symbol(
            snapshot_id,
            "legacy-example-monolith",
            SHA_MONOLITH_06,
            "src/main/java/org/pwte/example/service/CustomerOrderServicesImpl.java",
            "method",
            ".loadCustomer()",
            41,
            43,
        ),
    ]
    entities = {sym.record_id: sym for sym in symbols}
    return sources, entities


def test_catalog_step_06_handoff_resolves_postgresql_reads_writes_mappings_and_init() -> None:
    handoff = read_relationship_handoff(CATALOG_FIXTURE_DIR)
    sources = [
        json.loads(line)
        for line in (CATALOG_FIXTURE_DIR / "sources.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    graph = extract_database_access(
        snapshot_id=handoff.snapshot_id,
        sources=sources,
        entities=handoff.all_entities,
    )
    validate_project_contract(graph.model_dump(by_alias=True))

    assert len(graph.datastores) == 1
    ds = graph.datastores[0]
    assert ds.datastore_key == "postgresql:postgres:postgres"
    assert ds.kind == "postgresql"
    assert ds.host == "postgres"
    assert ds.port == 5432
    assert ds.database_name == "postgres"
    assert ds.resolution_status == "resolved"
    assert any("application.properties#L6-L6" in loc for loc in ds.evidence_locators)
    # Commented-out localhost URL on line 7 must never be selected.
    assert not any("#L7-L7" in loc for loc in ds.evidence_locators)

    tables_by_canon = {t.canonical_name: t for t in graph.tables}
    assert set(tables_by_canon) == {"category", "product", "productcategory"}

    symbols_by_obs = {
        fact.observation_id: fact.name
        for fact in handoff.all_entities.values()
        if isinstance(fact, SymbolObservationFact)
    }

    writes = [a for a in graph.accesses if a.access_kind == "write"]
    assert len(writes) == 1
    write_fact = writes[0]
    assert write_fact.table_key == "postgresql:postgres:postgres:product"
    assert write_fact.operations == ["jpa_persist"]
    assert write_fact.resolution_status == "resolved"
    assert symbols_by_obs[write_fact.symbol_observation_id or ""] == ".update()"
    assert any("ProductResource.java#L65-L65" in loc for loc in write_fact.evidence_locators)
    assert any("Product.java#L15-L45" in loc for loc in write_fact.evidence_locators)
    assert any("application.properties#L6-L6" in loc for loc in write_fact.evidence_locators)

    reads = [a for a in graph.accesses if a.access_kind == "read"]
    read_triples = {
        (symbols_by_obs.get(a.symbol_observation_id or ""), a.table_key, tuple(a.operations))
        for a in reads
    }
    assert read_triples == {
        (".get()", "postgresql:postgres:postgres:category", ("jpa_named_query",)),
        (
            ".getProductsByCategory()",
            "postgresql:postgres:postgres:product",
            ("jpa_named_native_query",),
        ),
        (
            ".getProductsByCategory()",
            "postgresql:postgres:postgres:productcategory",
            ("jpa_named_native_query",),
        ),
        (
            ".getProductsByCategory()",
            "postgresql:postgres:postgres:category",
            ("jpa_named_native_query",),
        ),
        (".update()", "postgresql:postgres:postgres:product", ("jpa_find",)),
    }

    # ProductCategory entity has NO runtime write; only mapping_only and init seed/DDL!
    pc_kinds = {
        a.access_kind
        for a in graph.accesses
        if a.table_key == "postgresql:postgres:postgres:productcategory"
    }
    assert pc_kinds == {"mapping_only", "init", "read"}

    inits = [a for a in graph.accesses if a.access_kind == "init"]
    assert {op for a in inits for op in a.operations} == {"sql_seed", "schema_generation"}


def test_step_06_monolith_db2_product_access_inheritance_commented_xml_and_dojo_isolation() -> None:
    snapshot_id = "d" * 64
    sources, entities = build_step_06_monolith_and_db2_fixture(snapshot_id)

    graph = extract_database_access(
        snapshot_id=snapshot_id,
        sources=sources,
        entities=entities,
    )
    validate_project_contract(graph.model_dump(by_alias=True))

    ds_by_key = {d.datastore_key: d for d in graph.datastores}
    assert "db2:storefront-db2:orderdb" in ds_by_key
    db2_ds = ds_by_key["db2:storefront-db2:orderdb"]
    assert db2_ds.kind == "db2"
    assert db2_ds.host == "storefront-db2"
    assert db2_ds.port == 50000
    assert db2_ds.container_name == "storefront-db2"
    assert db2_ds.resolution_status == "resolved"
    # Commented-out <dataSource> block (`wrong-commented-host` / `WRONGDB`) was ignored!
    assert all("wrong-commented-host" not in d.datastore_key for d in graph.datastores)

    # frontend-dojo's leftover persistence.xml & Common/*.sql stay isolated as unresolved!
    dojo_ds = ds_by_key["unresolved:legacy-example-frontend-dojo:jdbc/orderds"]
    assert dojo_ds.resolution_status == "unresolved"
    assert dojo_ds.resolution_reason == "unconfigured_jndi"
    assert dojo_ds.repo_id == "legacy-example-frontend-dojo"
    assert all(
        a.resolution_status == "unresolved" and a.datastore_key == dojo_ds.datastore_key
        for a in graph.accesses
        if a.repo_id == "legacy-example-frontend-dojo"
    )

    # Single-table inheritance maps ResidentialCustomer to CUSTOMER; @Embeddable Address is skipped.
    db2_tables = {
        t.canonical_name: t for t in graph.tables if t.datastore_key == "db2:storefront-db2:orderdb"
    }
    assert set(db2_tables) == {
        "customer",
        "category",
        "product",
        "prod_cat",
        "orders",
        "line_item",
        "favorites",
    }
    assert "ResidentialCustomer" in db2_tables["customer"].entity_names
    assert "address" not in db2_tables

    obs_names = {
        fact.observation_id: fact.name
        for fact in entities.values()
        if isinstance(fact, SymbolObservationFact)
    }

    # Verify monolith reads PRODUCT on Db2 via loadProduct() and never writes it.
    product_accesses = [
        a
        for a in graph.accesses
        if a.table_key == "db2:storefront-db2:orderdb:product" and a.resolution_status == "resolved"
    ]
    assert {a.access_kind for a in product_accesses} == {"read", "mapping_only", "init"}
    product_reads = [a for a in product_accesses if a.access_kind == "read"]
    assert len(product_reads) == 1
    assert obs_names[product_reads[0].symbol_observation_id or ""] == ".loadProduct()"
    assert product_reads[0].operations == ["jpa_find"]
    assert any("server.xml" in loc for loc in product_reads[0].evidence_locators)
    assert any("persistence.xml" in loc for loc in product_reads[0].evidence_locators)

    # Category and unused @NamedQuery("category.unused") produce ONLY mapping_only + init!
    category_accesses = [
        a
        for a in graph.accesses
        if a.table_key == "db2:storefront-db2:orderdb:category"
        and a.resolution_status == "resolved"
    ]
    assert {a.access_kind for a in category_accesses} == {"mapping_only", "init"}

    # FAVORITES from createOrderDB.sql has ONLY init (no mapping, read, or write).
    fav_accesses = [
        a for a in graph.accesses if a.table_key == "db2:storefront-db2:orderdb:favorites"
    ]
    assert {a.access_kind for a in fav_accesses} == {"init"}

    # LINE_ITEM has both dirty-checked write in updateLineItem() and persist write in addLineItem(),
    # while transient `new LineItem(); item.setPriceCurrent(...)` inside addLineItem() did NOT emit
    # a false dirty-write alongside `em.persist(item)`!
    li_writes = [
        (obs_names.get(a.symbol_observation_id or ""), tuple(a.operations))
        for a in graph.accesses
        if a.table_key == "db2:storefront-db2:orderdb:line_item" and a.access_kind == "write"
    ]
    assert set(li_writes) == {
        (".updateLineItem()", ("jpa_dirty_write",)),
        (".addLineItem()", ("jpa_persist",)),
    }


def test_step_05_server_env_placeholder_and_orm_xml_resolution() -> None:
    snapshot_id = "e" * 64
    sources = [
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_05,
            "CustomerOrderServices/ejbModule/META-INF/persistence.xml",
            """<persistence xmlns="http://java.sun.com/xml/ns/persistence" version="2.0">
                <persistence-unit name="CustomerOrderServices">
                    <jta-data-source>java:comp/env/jdbc/orderds</jta-data-source>
                </persistence-unit>
            </persistence>""",
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_05,
            "CustomerOrderServices/ejbModule/META-INF/orm.xml",
            """<entity-mappings xmlns="http://java.sun.com/xml/ns/persistence/orm" version="2.0">
                <package>org.pwte.example.domain</package>
                <entity class="Product">
                    <table name="PRODUCT"/>
                    <named-query name="product.findAll">
                        <query>SELECT p FROM Product p JOIN p.categories c</query>
                    </named-query>
                </entity>
            </entity-mappings>""",
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_05,
            "liberty/server.xml",
            """<server>
                <dataSource id="OrderDS" jndiName="jdbc/orderds">
                    <properties.db2.jcc
                        serverName="${env.DB2_HOST}"
                        portNumber="${env.DB2_PORT}"
                        databaseName="${env.DB2_DB}"/>
                </dataSource>
            </server>""",
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_05,
            "liberty/server.env",
            "# Liberty env\nDB2_HOST=storefront-db2\nDB2_PORT=50000\nDB2_DB=ORDERDB\n",
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_05,
            "CustomerOrderServices/ejbModule/org/pwte/example/domain/Category.java",
            (
                "package org.pwte.example.domain;\n"
                "import javax.persistence.Entity;\n"
                "@Entity public class Category {}\n"
            ),
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_05,
            "CustomerOrderServices/ejbModule/org/pwte/example/domain/Product.java",
            """package org.pwte.example.domain;
            import javax.persistence.*;
            import java.util.Collection;
            @Entity
            public class Product {
                @ManyToMany
                @JoinTable(name = "PROD_CAT")
                private Collection<Category> categories;
            }""",
        ),
        _source(
            "legacy-example-monolith",
            SHA_MONOLITH_05,
            "CustomerOrderServices/ejbModule/org/pwte/example/service/ProductSearchServiceImpl.java",
            """package org.pwte.example.service;
            import javax.persistence.*;
            import java.util.List;
            public class ProductSearchServiceImpl {
                @PersistenceContext(unitName = "CustomerOrderServices")
                private EntityManager em;
                public List<?> all() {
                    return em.createNamedQuery("product.findAll").getResultList();
                }
            }""",
        ),
    ]

    graph = extract_database_access(snapshot_id=snapshot_id, sources=sources)
    assert len(graph.datastores) == 1
    ds = graph.datastores[0]
    assert ds.datastore_key == "db2:storefront-db2:orderdb"
    assert ds.resolution_status == "resolved"
    assert any("liberty/server.env#L2-L2" in loc for loc in ds.evidence_locators)
    assert any("liberty/server.env#L4-L4" in loc for loc in ds.evidence_locators)

    # orm.xml <table name="PRODUCT"/> overrides JPA default class name, and JPQL JOIN p.categories
    # resolves Product (PRODUCT), Category (Category), AND @JoinTable PROD_CAT!
    tables_by_canon = {t.canonical_name: t for t in graph.tables}
    assert tables_by_canon["product"].name == "PRODUCT"
    assert tables_by_canon["product"].naming_source == "explicit"

    read_tables = {a.table_key for a in graph.accesses if a.access_kind == "read"}
    assert read_tables == {
        "db2:storefront-db2:orderdb:product",
        "db2:storefront-db2:orderdb:category",
        "db2:storefront-db2:orderdb:prod_cat",
    }


def test_unknown_access_unresolved_placeholder_ambiguous_and_unsupported_bindings() -> None:
    snapshot_id = "f" * 64
    sha = "a" * 40
    sources = [
        # 1. Component with unresolved ${env.MISSING_HOST} placeholder + dynamic/unknown JPA calls
        _source(
            "unresolved-service",
            sha,
            "src/main/resources/META-INF/persistence.xml",
            (
                '<persistence><persistence-unit name="u1">'
                "<jta-data-source>jdbc/ds</jta-data-source>"
                "</persistence-unit></persistence>"
            ),
        ),
        _source(
            "unresolved-service",
            sha,
            "liberty/server.xml",
            (
                '<server><dataSource jndiName="jdbc/ds">'
                '<properties.db2.jcc serverName="${env.MISSING_HOST}" databaseName="ORDERDB"/>'
                "</dataSource></server>"
            ),
        ),
        _source(
            "unresolved-service",
            sha,
            "src/Repo.java",
            """import javax.persistence.*;
            public class Repo {
                @PersistenceContext EntityManager em;
                public Object runDynamic(String userFilter, Class<?> cls, Object mystery) {
                    em.createQuery("SELECT x FROM UnknownEntity x WHERE " + userFilter);
                    em.createNamedQuery("undefined.named.query");
                    em.persist(mystery);
                    return em.find(cls, 1);
                }
            }""",
        ),
        # 2. Component with conflicting active <dataSource> blocks for the same JNDI name
        _source(
            "ambiguous-service",
            sha,
            "META-INF/persistence.xml",
            (
                '<persistence><persistence-unit name="amb">'
                "<jta-data-source>jdbc/amb</jta-data-source>"
                "</persistence-unit></persistence>"
            ),
        ),
        _source(
            "ambiguous-service",
            sha,
            "liberty/server.xml",
            """<server>
                <dataSource id="ds1" jndiName="jdbc/amb">
                    <properties.db2.jcc
                        serverName="db2-a" portNumber="50000" databaseName="DBA"/>
                </dataSource>
                <dataSource id="ds2" jndiName="jdbc/amb">
                    <properties.db2.jcc
                        serverName="db2-b" portNumber="50000" databaseName="DBB"/>
                </dataSource>
            </server>""",
        ),
        # 3. Component with unsupported non-JDBC datasource URL
        _source(
            "unsupported-service",
            sha,
            "src/main/resources/application.properties",
            "quarkus.datasource.url=r2dbc:postgresql://postgres:5432/postgres\n",
        ),
    ]

    graph = extract_database_access(snapshot_id=snapshot_id, sources=sources)
    validate_project_contract(graph.model_dump(by_alias=True))

    ds_by_repo = {d.repo_id: d for d in graph.datastores}
    assert ds_by_repo["unresolved-service"].resolution_status == "unresolved"
    assert ds_by_repo["unresolved-service"].resolution_reason == "unresolved_placeholder"
    assert ds_by_repo["unresolved-service"].unresolved_placeholders == ["${env.MISSING_HOST}"]

    assert ds_by_repo["ambiguous-service"].resolution_status == "ambiguous"
    assert ds_by_repo["ambiguous-service"].resolution_reason == "conflicting_datasources"

    assert ds_by_repo["unsupported-service"].resolution_status == "unsupported"
    assert ds_by_repo["unsupported-service"].resolution_reason == "unsupported_datasource_url"

    unknown_ops = [a for a in graph.accesses if a.repo_id == "unresolved-service"]
    assert len(unknown_ops) == 4
    assert all(a.access_kind == "unknown" for a in unknown_ops)
    assert all(a.table_id is None for a in unknown_ops)
    assert all(a.resolution_status == "unresolved" for a in unknown_ops)


def test_panache_criteria_jdbc_quarkus_profiles_comments_and_order_determinism() -> None:
    snapshot_id = "c" * 64
    sha = "b" * 40
    sources = [
        _source(
            "modern-svc",
            sha,
            "src/main/resources/application.properties",
            """%dev.quarkus.datasource.jdbc.url=jdbc:postgresql://localhost:5432/devdb
%test.quarkus.datasource.jdbc.url=jdbc:h2:mem:testdb
quarkus.datasource.jdbc.url=jdbc:postgresql://default-pg:5432/appdb
%prod.quarkus.datasource.jdbc.url=jdbc:postgresql://prod-pg:5432/appdb
""",
        ),
        _source(
            "modern-svc",
            sha,
            "src/main/java/app/Item.java",
            """package app;
import io.quarkus.hibernate.orm.panache.PanacheEntity;
import javax.persistence.Entity;
import javax.persistence.Table;

@Entity
@Table(name = "items")
public class Item extends PanacheEntity {
    public String label;
}
""",
        ),
        _source(
            "modern-svc",
            sha,
            "src/main/java/app/AuditLog.java",
            """package app;
import javax.persistence.Entity;
import javax.persistence.Table;

@Entity
@Table(name = "audit_logs")
public class AuditLog {}
""",
        ),
        _source(
            "modern-svc",
            sha,
            "src/main/java/app/ItemService.java",
            """package app;
import javax.persistence.EntityManager;
import javax.persistence.PersistenceContext;
import javax.persistence.criteria.CriteriaBuilder;
import javax.persistence.criteria.CriteriaQuery;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.util.List;

public class ItemService {
    @PersistenceContext
    EntityManager em;

    Connection conn;

    public List<Item> readAndWrite() throws Exception {
        // em.remove(new Item());
        /* Item.deleteAll(); */
        List<Item> all = Item.listAll();
        Item created = new Item();
        created.persist();

        CriteriaBuilder cb = em.getCriteriaBuilder();
        CriteriaQuery<AuditLog> cq = cb.createQuery(AuditLog.class);
        cq.from(AuditLog.class);
        em.createQuery(cq).getResultList();

        PreparedStatement ps = conn.prepareStatement("DELETE FROM audit_logs WHERE id = ?");
        ps.execute();
        return all;
    }
}
""",
        ),
    ]

    forward = extract_database_access(snapshot_id=snapshot_id, sources=sources)
    reverse = extract_database_access(snapshot_id=snapshot_id, sources=list(reversed(sources)))
    assert forward == reverse

    assert len(forward.datastores) == 1
    assert forward.datastores[0].datastore_key == "postgresql:prod-pg:appdb"

    kinds_by_table: dict[str | None, set[tuple[str, tuple[str, ...]]]] = {}
    for acc in forward.accesses:
        kinds_by_table.setdefault(acc.table_key, set()).add(
            (acc.access_kind, tuple(acc.operations))
        )

    assert kinds_by_table["postgresql:prod-pg:appdb:items"] == {
        ("mapping_only", ("entity_mapping",)),
        ("read", ("panache_read",)),
        ("write", ("panache_write",)),
    }
    assert kinds_by_table["postgresql:prod-pg:appdb:audit_logs"] == {
        ("mapping_only", ("entity_mapping",)),
        ("read", ("jpa_criteria_read",)),
        ("write", ("jdbc_query",)),
    }


def test_multi_persistence_unit_disambiguation_and_ambiguity() -> None:
    snapshot_id = "9" * 64
    sha = "1" * 40
    sources = [
        _source(
            "dual-pu-svc",
            sha,
            "META-INF/persistence.xml",
            """<persistence>
                <persistence-unit name="pu-orders">
                    <jta-data-source>jdbc/orders</jta-data-source>
                </persistence-unit>
                <persistence-unit name="pu-catalog">
                    <jta-data-source>jdbc/catalog</jta-data-source>
                </persistence-unit>
            </persistence>""",
        ),
        _source(
            "dual-pu-svc",
            sha,
            "liberty/server.xml",
            """<server>
                <dataSource jndiName="jdbc/orders">
                    <properties.db2.jcc
                        serverName="db2-host" portNumber="50000" databaseName="ORDERDB"/>
                </dataSource>
                <dataSource jndiName="jdbc/catalog">
                    <properties.postgresql
                        serverName="pg-host" portNumber="5432" databaseName="catalogdb"/>
                </dataSource>
            </server>""",
        ),
        _source(
            "dual-pu-svc",
            sha,
            "src/Order.java",
            'import javax.persistence.*; @Entity @Table(name="ORDERS") public class Order {}',
        ),
        _source(
            "dual-pu-svc",
            sha,
            "src/ExplicitUnitDao.java",
            """import javax.persistence.*;
            public class ExplicitUnitDao {
                @PersistenceContext(unitName = "pu-orders")
                EntityManager em;
                public Order findOrder(int id) { return em.find(Order.class, id); }
            }""",
        ),
        _source(
            "dual-pu-svc",
            sha,
            "src/AmbiguousUnitDao.java",
            """import javax.persistence.*;
            public class AmbiguousUnitDao {
                @PersistenceContext
                EntityManager em;
                public Object queryRaw() {
                    return em.createNativeQuery("SELECT * FROM ORDERS").getResultList();
                }
            }""",
        ),
    ]

    graph = extract_database_access(snapshot_id=snapshot_id, sources=sources)
    reads = [a for a in graph.accesses if a.access_kind == "read"]
    by_path = {a.source_span.path: a for a in reads}

    assert by_path["src/ExplicitUnitDao.java"].resolution_status == "resolved"
    assert by_path["src/ExplicitUnitDao.java"].datastore_key == "db2:db2-host:orderdb"

    assert by_path["src/AmbiguousUnitDao.java"].resolution_status == "ambiguous"
    assert by_path["src/AmbiguousUnitDao.java"].resolution_reason == "ambiguous_persistence_unit"


def test_library_syntax_parsers_sqlglot_javaproperties_and_dotenv_preserve_spans() -> None:
    from migration_assistant.adapters.outbound.database import (
        DotenvConfigParser,
        JavaPropertiesConfigParser,
        SqlglotJpqlQueryParser,
        SqlglotSqlQueryParser,
    )
    from migration_assistant.domain.database import (
        EntityFieldRelation,
        JpaEntityMeta,
        default_database_rules,
        make_span,
    )

    rules = default_database_rules()
    assert rules.jdbc_vendors["db2"].default_port == 50000
    assert rules.jdbc_vendors["postgresql"].default_port == 5432

    # 1. javaproperties multi-line continuation, unicode escape, comments, and Quarkus profiles.
    prop_parser = JavaPropertiesConfigParser()
    props_text = (
        "# header comment\n"
        "! bang comment\n"
        "%dev.quarkus.datasource.url = jdbc:h2:mem:dev\n"
        "quarkus.datasource.jdbc.url = jdbc:postgresql://pg-host:5432/\\\n"
        "    app_db\n"
        "custom.label = caf\\u00e9\n"
    )
    prop_entries = prop_parser.parse(props_text)
    assert [(e.key, e.profile, e.value, e.start_line, e.end_line) for e in prop_entries] == [
        ("quarkus.datasource.url", "dev", "jdbc:h2:mem:dev", 3, 3),
        ("quarkus.datasource.jdbc.url", None, "jdbc:postgresql://pg-host:5432/app_db", 4, 5),
        ("custom.label", None, "café", 6, 6),
    ]

    # 2. python-dotenv export prefix, quotes, inline comments, and exact line numbers.
    env_parser = DotenvConfigParser()
    env_text = (
        "# Liberty environment\n"
        'export DB2_HOST="storefront-db2"\n'
        "DB2_PORT=50000 # inline comment\n"
        "DB2_DB='ORDERDB'\n"
    )
    env_entries = env_parser.parse(env_text)
    assert [(e.key, e.value, e.start_line, e.end_line) for e in env_entries] == [
        ("DB2_HOST", "storefront-db2", 2, 2),
        ("DB2_PORT", "50000", 3, 3),
        ("DB2_DB", "ORDERDB", 4, 4),
    ]

    # 3. sqlglot multi-statement splitter, CTE filtering, Db2 tablespace/WITH UR, and JPQL joins.
    sql_parser = SqlglotSqlQueryParser()
    jpql_parser = SqlglotJpqlQueryParser()
    script = (
        "-- leading comment\n"
        "CONNECT TO ORDERDB;\n"
        "CREATE SEQUENCE ORDER_SEQ START WITH 1;\n"
        "CREATE TABLE LINE_ITEM (\n"
        "    ORDER_ID INT NOT NULL\n"
        ") IN USERSPACE1;\n"
        "/* block\n"
        "comment */\n"
        "WITH recent AS (SELECT * FROM ORDERS) "
        "SELECT r.ID, p.ID FROM recent r, PRODUCT p WITH UR;\n"
    )
    splits = sql_parser.split_script(script)
    assert [(st, en) for _, st, en in splits] == [(2, 2), (3, 3), (4, 6), (9, 9)]

    conn_q = sql_parser.analyze_sql(splits[0][0], is_script_file=True)
    assert conn_q is not None and conn_q.connected_database == "ORDERDB"

    seq_q = sql_parser.analyze_sql(splits[1][0], is_script_file=True)
    assert seq_q is not None and seq_q.access_kind == "init" and seq_q.tables == ()

    tbl_q = sql_parser.analyze_sql(splits[2][0], is_script_file=True)
    assert tbl_q is not None and [t.name for t in tbl_q.tables] == ["LINE_ITEM"]

    cte_select = sql_parser.analyze_sql(splits[3][0], is_script_file=False)
    assert cte_select is not None
    assert cte_select.access_kind == "read"
    assert [t.name for t in cte_select.tables] == ["ORDERS", "PRODUCT"]

    dummy_span = make_span("repo", "a" * 40, "src/Product.java", 1, 10)
    entities = {
        "Product": JpaEntityMeta(
            class_name="Product",
            qualified_name="demo.Product",
            entity_name="Product",
            explicit_table="PRODUCT",
            schema_name=None,
            superclass_name=None,
            inheritance_strategy=None,
            is_panache=False,
            span=dummy_span,
            field_relations={
                "categories": EntityFieldRelation(
                    field_name="categories",
                    target_type="Category",
                    join_table="PROD_CAT",
                    join_table_span=dummy_span,
                )
            },
        ),
        "Category": JpaEntityMeta(
            class_name="Category",
            qualified_name="demo.Category",
            entity_name="Category",
            explicit_table="CATEGORY",
            schema_name=None,
            superclass_name=None,
            inheritance_strategy=None,
            is_panache=False,
            span=dummy_span,
        ),
    }
    jpql_fetch = jpql_parser.analyze_jpql(
        "SELECT p FROM Product p JOIN FETCH p.categories c WHERE c.id = ?1",
        entities,
    )
    assert jpql_fetch.access_kind == "read"
    assert jpql_fetch.entity_names == ("Product", "Category")
    assert jpql_fetch.extra_join_tables == ("PROD_CAT",)

    jpql_in = jpql_parser.analyze_jpql(
        "SELECT c FROM Product p, IN(p.categories) c WHERE p.id = :pid",
        entities,
    )
    assert jpql_in.access_kind == "read"
    assert jpql_in.entity_names == ("Product", "Category")
    assert jpql_in.extra_join_tables == ("PROD_CAT",)


def test_panache_repository_and_custom_plugin_adapter_extensibility() -> None:
    from migration_assistant.adapters.outbound.database import create_default_database_extractor
    from migration_assistant.application.ports.database_extraction import (
        DatabaseAccessAdapter,
        DatabaseBindingAdapter,
    )
    from migration_assistant.domain.database import (
        CandidateDatastoreBinding,
        ComponentAccessInput,
        ComponentAccessOutput,
        ComponentBindingInput,
        ExtractedAccessOperation,
        ExtractedTableMapping,
        make_span,
    )

    class CustomNoSqlPluginAdapter(DatabaseBindingAdapter, DatabaseAccessAdapter):
        """Example plug-in adapter demonstrating future Quarkus/Jakarta NoSQL or Spring Data."""

        adapter_name = "custom-nosql-plugin"

        def extract_bindings(self, ctx: ComponentBindingInput) -> list[CandidateDatastoreBinding]:
            for src in ctx.files:
                if src.name == "nosql.json":
                    data = json.loads(src.content)
                    host = data["host"]
                    db = data["database"]
                    return [
                        CandidateDatastoreBinding(
                            repo_id=ctx.repo_id,
                            binding_name="mongo-default",
                            datastore_key=f"mongodb:{host}:{db.lower()}",
                            kind="mongodb",
                            host=host,
                            port=27017,
                            database_name=db,
                            canonical_database_name=db.lower(),
                            container_name=None,
                            resolution_status="resolved",
                            resolution_reason=None,
                            jndi_name=None,
                            persistence_unit="mongo-default",
                            raw_locator=f"mongodb://{host}:27017/{db}",
                            unresolved_placeholders=[],
                            file_ids={src.file_id},
                            spans=[src.full_span],
                        )
                    ]
            return []

        def extract_access(self, ctx: ComponentAccessInput) -> ComponentAccessOutput:
            out = ComponentAccessOutput()
            for src in ctx.files:
                if src.name == "BasketDocument.java" and "@MongoCollection" in src.content:
                    sp = make_span(src.repo_id, src.commit_sha, src.path, 1, 3)
                    out.mappings.append(
                        ExtractedTableMapping(
                            table_name="baskets",
                            schema_name=None,
                            naming_source="explicit",
                            entity_name="BasketDocument",
                            alias_entity_names=(),
                            operation="document_mapping",
                            source_span=sp,
                            enclosing_class="BasketDocument",
                            enclosing_class_span=sp,
                        )
                    )
                    out.operations.append(
                        ExtractedAccessOperation(
                            access_kind="write",
                            operation="mongo_upsert",
                            source_span=sp,
                            target_entity="BasketDocument",
                            enclosing_class="BasketDocument",
                            enclosing_class_span=sp,
                        )
                    )
            return out

    snapshot_id = "e" * 64
    sha = "d" * 40
    sources = [
        # 1. Quarkus PanacheRepository<Ticket> component
        _source(
            "quarkus-repo-svc",
            sha,
            "src/main/resources/application.properties",
            "quarkus.datasource.jdbc.url=jdbc:postgresql://pg:5432/tickets\n",
        ),
        _source(
            "quarkus-repo-svc",
            sha,
            "src/main/java/demo/Ticket.java",
            (
                "package demo;\n"
                "import javax.persistence.*;\n"
                '@Entity @Table(name = "tickets") public class Ticket {}\n'
            ),
        ),
        _source(
            "quarkus-repo-svc",
            sha,
            "src/main/java/demo/TicketRepository.java",
            (
                "package demo;\n"
                "import io.quarkus.hibernate.orm.panache.PanacheRepository;\n"
                "public class TicketRepository implements PanacheRepository<Ticket> {\n"
                "    public Ticket loadOne(Long id) { return findById(id); }\n"
                "    public void saveOne(Ticket t) { persist(t); }\n"
                "}\n"
            ),
        ),
        # 2. Custom NoSQL plug-in component
        _source(
            "nosql-basket-svc",
            sha,
            "config/nosql.json",
            '{"host": "mongo-store", "database": "CartDB"}\n',
        ),
        _source(
            "nosql-basket-svc",
            sha,
            "src/BasketDocument.java",
            '@MongoCollection("baskets")\npublic class BasketDocument {}\n',
        ),
    ]

    extractor = create_default_database_extractor()
    plugin = CustomNoSqlPluginAdapter()
    extractor.register_binding_adapter(plugin)
    extractor.register_access_adapter(plugin)

    graph = extract_database_access(snapshot_id=snapshot_id, sources=sources, extractor=extractor)
    validate_project_contract(graph.model_dump(by_alias=True, exclude_none=True))

    # PanacheRepository<Ticket> reads and writes resolved to postgresql:pg:tickets:tickets
    repo_kinds = {
        a.access_kind
        for a in graph.accesses
        if a.repo_id == "quarkus-repo-svc" and a.table_key == "postgresql:pg:tickets:tickets"
    }
    assert repo_kinds == {"mapping_only", "read", "write"}

    # Plug-in NoSQL adapter populates Datastore, Table/collection, mapping_only, and write.
    mongo_ds = {d.datastore_key: d for d in graph.datastores}
    assert "mongodb:mongo-store:cartdb" in mongo_ds
    mongo_kinds = {
        a.access_kind
        for a in graph.accesses
        if a.repo_id == "nosql-basket-svc" and a.table_key == "mongodb:mongo-store:cartdb:baskets"
    }
    assert mongo_kinds == {"mapping_only", "write"}


def test_default_database_rules_are_pure_in_memory_and_injectable() -> None:
    from migration_assistant.adapters.outbound.database import create_default_database_extractor
    from migration_assistant.domain.database import (
        DEFAULT_DATABASE_RULES,
        DatabaseRulesCatalog,
        JdbcVendorRule,
        default_database_rules,
        parse_datastore_url,
    )

    rules = default_database_rules()
    assert rules is DEFAULT_DATABASE_RULES
    assert rules.jdbc_vendors["db2"].default_port == 50000
    assert rules.jdbc_vendors["postgresql"].default_port == 5432
    assert rules.liberty.vendor_keywords["db2"] == "db2"
    assert rules.liberty.vendor_keywords["postgres"] == "postgresql"
    assert {ds.kind for ds in rules.docker_compose.datastores} == {
        "postgresql",
        "db2",
        "mysql",
        "mariadb",
    }
    assert rules.standalone_sql.image_vendor_keywords["db2"] == "db2"
    assert rules.standalone_sql.env_database_keys["postgresql"] == ("POSTGRES_DB",)

    custom_catalog = DatabaseRulesCatalog(
        jdbc_vendors={
            **rules.jdbc_vendors,
            "customdb": JdbcVendorRule(kind="customdb", default_port=1234, embedded=False),
        }
    )
    parsed = parse_datastore_url("jdbc:customdb://custom-host/mydb", rules=custom_catalog)
    assert parsed.status == "resolved"
    assert parsed.kind == "customdb"
    assert parsed.host == "custom-host"
    assert parsed.port == 1234
    assert parsed.database_name == "mydb"

    extractor = create_default_database_extractor(rules=custom_catalog)
    assert extractor.rules is custom_catalog


def test_parse_datastore_url_non_jdbc_and_table_resource_kind_default() -> None:
    from migration_assistant.domain.database import default_database_rules, parse_datastore_url
    from shared_contracts.records import TableContext

    rules = default_database_rules()

    denied = parse_datastore_url("mongodb://mongo:27017/cart", rules=rules, allow_non_jdbc=False)
    assert denied.status == "unsupported"
    assert denied.kind == "mongodb"
    assert denied.reason == "unsupported_datastore_scheme"

    allowed = parse_datastore_url("mongodb://mongo:27017/cart", rules=rules, allow_non_jdbc=True)
    assert allowed.status == "resolved"
    assert allowed.kind == "mongodb"
    assert allowed.host == "mongo"
    assert allowed.port == 27017
    assert allowed.database_name == "cart"

    assert TableContext.model_fields["resource_kind"].default == "table"


def test_multi_module_repo_isolation() -> None:
    snapshot_id = "1" * 64
    sha = "2" * 40
    sources = [
        # Module A: orders-module (Db2)
        _source("monorepo", sha, "orders-module/pom.xml", "<project/>"),
        _source(
            "monorepo",
            sha,
            "orders-module/src/main/resources/META-INF/persistence.xml",
            (
                '<persistence><persistence-unit name="orders-pu">'
                "<jta-data-source>jdbc/appds</jta-data-source>"
                "</persistence-unit></persistence>"
            ),
        ),
        _source(
            "monorepo",
            sha,
            "orders-module/src/main/liberty/config/server.xml",
            (
                '<server><dataSource jndiName="jdbc/appds">'
                '<properties.db2.jcc serverName="db2-orders" portNumber="50000" '
                'databaseName="ORDERDB"/>'
                "</dataSource></server>"
            ),
        ),
        _source(
            "monorepo",
            sha,
            "orders-module/src/main/java/demo/OrderEntity.java",
            'import javax.persistence.*; @Entity @Table(name="ORDERS") public class OrderEntity {}',
        ),
        # Module B: catalog-module (PostgreSQL)
        _source("monorepo", sha, "catalog-module/pom.xml", "<project/>"),
        _source(
            "monorepo",
            sha,
            "catalog-module/src/main/resources/META-INF/persistence.xml",
            (
                '<persistence><persistence-unit name="catalog-pu">'
                "<jta-data-source>jdbc/appds</jta-data-source>"
                "</persistence-unit></persistence>"
            ),
        ),
        _source(
            "monorepo",
            sha,
            "catalog-module/src/main/liberty/config/server.xml",
            (
                '<server><dataSource jndiName="jdbc/appds">'
                '<properties.postgresql serverName="pg-catalog" portNumber="5432" '
                'databaseName="CATALOGDB"/>'
                "</dataSource></server>"
            ),
        ),
        _source(
            "monorepo",
            sha,
            "catalog-module/src/main/java/demo/ProductEntity.java",
            (
                "import javax.persistence.*; "
                '@Entity @Table(name="PRODUCTS") public class ProductEntity {}'
            ),
        ),
    ]

    graph = extract_database_access(snapshot_id=snapshot_id, sources=sources)
    validate_project_contract(graph.model_dump(by_alias=True))

    ds_keys = {d.datastore_key for d in graph.datastores}
    assert ds_keys == {"db2:db2-orders:orderdb", "postgresql:pg-catalog:catalogdb"}
    assert all(t.resource_kind == "table" for t in graph.tables)

    tables_by_ds = {t.canonical_name: t.datastore_key for t in graph.tables}
    assert tables_by_ds == {
        "orders": "db2:db2-orders:orderdb",
        "products": "postgresql:pg-catalog:catalogdb",
    }
