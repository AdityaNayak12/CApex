from logging.config import fileConfig
from alembic import context
from sqlalchemy import engine_from_config, pool

from app.db.base import Base
from app.db.session import database_url
from app.db import registry  # noqa: F401 - register every table

config = context.config
config.set_main_option("sqlalchemy.url", database_url())
if config.config_file_name:
    fileConfig(config.config_file_name)
target_metadata = Base.metadata
# Created by migrations, not models (the audit-pack transition triggers read it): autogenerate must not drop it.
MIGRATION_ONLY_TABLES = {"audit_pack_transition_tokens"}


def include_name(name, type_, parent_names) -> bool:
    return not (type_ == "table" and name in MIGRATION_ONLY_TABLES)


def run_migrations_offline() -> None:
    context.configure(url=config.get_main_option("sqlalchemy.url"), target_metadata=target_metadata, literal_binds=True, include_name=include_name)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(config.get_section(config.config_ini_section, {}), prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        if connection.dialect.name == "postgresql":
            # Revision ids exceed alembic's default varchar(32) version column.
            connection.exec_driver_sql("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(255) NOT NULL, CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))")
            connection.exec_driver_sql("ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(255)")
            connection.commit()
        context.configure(connection=connection, target_metadata=target_metadata, include_name=include_name)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
