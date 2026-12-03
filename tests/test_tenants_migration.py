from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text


def test_tenant_domains_migration_is_reversible(tmp_path: Path, monkeypatch) -> None:
    url = f"sqlite+pysqlite:///{tmp_path / 'migration.db'}"
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE tenants (id VARCHAR(36) PRIMARY KEY)"))
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    monkeypatch.setenv("SYSTUTOR_DATABASE_URL", url)
    command.stamp(config, "20260715_0010")
    command.upgrade(config, "20261202_0011")
    columns = {column["name"] for column in inspect(engine).get_columns("tenants")}
    assert {"domain", "site_suffix"}.issubset(columns)
    assert {"uq_tenants_domain", "uq_tenants_site_suffix"}.issubset(
        {i["name"] for i in inspect(engine).get_indexes("tenants")}
    )
    command.downgrade(config, "20260715_0010")
    assert "domain" not in {c["name"] for c in inspect(engine).get_columns("tenants")}
    command.upgrade(config, "20261202_0011")
    assert "site_suffix" in {c["name"] for c in inspect(engine).get_columns("tenants")}
