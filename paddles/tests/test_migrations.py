import importlib.util
import os

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect
from sqlalchemy.pool import StaticPool

from paddles import models


MIGRATION_PATH = os.path.join(
    os.path.dirname(__file__), '..', '..', 'alembic', 'versions',
    'b7c4e8f21a9d_add_run_tags_table.py',
)


def load_migration():
    spec = importlib.util.spec_from_file_location(
        'b7c4e8f21a9d_add_run_tags_table', MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def engine():
    # In-memory so this never touches the shared test DB.
    engine = create_engine(
        'sqlite://',
        connect_args={'check_same_thread': False},
        poolclass=StaticPool,
    )
    yield engine
    engine.dispose()


def run_upgrade(engine):
    migration = load_migration()
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            migration.upgrade()


def assert_run_tags_schema(engine):
    inspector = inspect(engine)
    assert 'run_tags' in inspector.get_table_names()
    index_names = {ix['name'] for ix in inspector.get_indexes('run_tags')}
    assert {'ix_run_tags_run_id', 'ix_run_tags_tag'} <= index_names
    unique_names = {
        uc['name'] for uc in inspector.get_unique_constraints('run_tags')}
    assert 'uq_run_tags_run_id_tag' in unique_names


class TestRunTagsMigration(object):

    def test_upgrade_after_create_all(self, engine):
        # container_start.sh runs `pecan populate` (create_all) before
        # `alembic upgrade head`, so run_tags may already exist.
        models.Base.metadata.create_all(engine)
        run_upgrade(engine)
        assert_run_tags_schema(engine)

    def test_upgrade_without_run_tags(self, engine):
        tables = [
            t for t in models.Base.metadata.sorted_tables
            if t.name != 'run_tags'
        ]
        models.Base.metadata.create_all(engine, tables=tables)
        assert 'run_tags' not in inspect(engine).get_table_names()
        run_upgrade(engine)
        assert_run_tags_schema(engine)
