"""Real transaction and distributed lease tests for the isolated MongoDB replica set."""

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.database import MongoDatabase
from app.models.metrics import MetricRecord, MetricSource
from app.repository.google_sync_lease_repository import GoogleSyncLeaseRepository
from app.repository.metrics_repository import MetricsRepository
from tests.mongo_test_environment import (
    assert_isolated_mongo_test_target,
    configure_isolated_mongo_test_environment,
)


class FailingMetricsRepository(MetricsRepository):
    """Fails after a transactional write to prove the transaction rolls it back."""

    async def upsert_many(self, metrics, session) -> None:
        await super().upsert_many(metrics[:1], session)
        raise RuntimeError("forced transactional write failure")


async def _reset(database: MongoDatabase) -> None:
    await database.database[MetricsRepository.collection_name].drop()
    await database.database[GoogleSyncLeaseRepository.collection_name].drop()


def test_google_sync_lease_prevents_concurrent_owners_and_preserves_owner_release(monkeypatch) -> None:
    async def scenario() -> None:
        settings = configure_isolated_mongo_test_environment(monkeypatch)
        assert_isolated_mongo_test_target(settings)
        database = MongoDatabase(settings)
        database.connect()
        try:
            await _reset(database)
            metrics = MetricsRepository(database)
            first_worker = GoogleSyncLeaseRepository(database, metrics)
            second_worker = GoogleSyncLeaseRepository(database, metrics)
            attempts = await asyncio.gather(
                first_worker.acquire("site-a", MetricSource.GA4, date(2026, 10, 10), date(2026, 10, 10)),
                second_worker.acquire("site-a", MetricSource.GA4, date(2026, 10, 10), date(2026, 10, 10)),
                return_exceptions=True,
            )
            leases = [attempt for attempt in attempts if not isinstance(attempt, Exception)]
            assert len(leases) == 1
            assert isinstance(next(attempt for attempt in attempts if isinstance(attempt, Exception)), Exception)
            lease = leases[0]

            await second_worker.release(replace(lease, owner_id="other-worker"))
            assert await database.database[GoogleSyncLeaseRepository.collection_name].count_documents({}) == 1
            await first_worker.store(
                lease,
                [
                    MetricRecord(
                        site_id="site-a",
                        metric_date=date(2026, 10, 10),
                        source=MetricSource.GA4,
                        users=4,
                    )
                ],
            )
            assert await database.database[MetricsRepository.collection_name].count_documents({}) == 1
            indexes = await database.database[GoogleSyncLeaseRepository.collection_name].index_information()
            assert indexes["google_sync_lease_scope"]["unique"] is True
            assert indexes["google_sync_lease_expiry"]["expireAfterSeconds"] == 0
            await first_worker.release(lease)
            assert await database.database[GoogleSyncLeaseRepository.collection_name].count_documents({}) == 0
        finally:
            await _reset(database)
            database.close()

    asyncio.run(scenario())


def test_google_sync_transaction_rolls_back_failed_import(monkeypatch) -> None:
    async def scenario() -> None:
        settings = configure_isolated_mongo_test_environment(monkeypatch)
        assert_isolated_mongo_test_target(settings)
        database = MongoDatabase(settings)
        database.connect()
        try:
            await _reset(database)
            leases = GoogleSyncLeaseRepository(database, FailingMetricsRepository(database))
            lease = await leases.acquire(
                "site-a", MetricSource.SEARCH_CONSOLE, date(2026, 10, 10), date(2026, 10, 10)
            )
            records = [
                MetricRecord(
                    site_id="site-a",
                    metric_date=date(2026, 10, 10),
                    source=MetricSource.SEARCH_CONSOLE,
                    clicks=3,
                ),
                MetricRecord(
                    site_id="site-a",
                    publication_id="publication-a",
                    metric_date=date(2026, 10, 10),
                    source=MetricSource.SEARCH_CONSOLE,
                    clicks=1,
                ),
            ]
            with pytest.raises(RuntimeError, match="forced"):
                await leases.store(lease, records)
            assert await database.database[MetricsRepository.collection_name].count_documents({}) == 0
            await leases.release(lease)
        finally:
            await _reset(database)
            database.close()

    asyncio.run(scenario())


def test_expired_lease_cannot_write_and_a_new_worker_can_recover(monkeypatch) -> None:
    async def scenario() -> None:
        settings = configure_isolated_mongo_test_environment(monkeypatch)
        assert_isolated_mongo_test_target(settings)
        database = MongoDatabase(settings)
        database.connect()
        try:
            await _reset(database)
            metrics = MetricsRepository(database)
            original_worker = GoogleSyncLeaseRepository(database, metrics)
            recovery_worker = GoogleSyncLeaseRepository(database, metrics)
            lease = await original_worker.acquire(
                "site-a", MetricSource.GA4, date(2026, 10, 10), date(2026, 10, 10)
            )
            await database.database[GoogleSyncLeaseRepository.collection_name].update_one(
                {"owner_id": lease.owner_id},
                {"$set": {"expires_at": datetime.now(UTC) - timedelta(seconds=1)}},
            )
            with pytest.raises(Exception, match="lease expired"):
                await original_worker.store(
                    lease,
                    [
                        MetricRecord(
                            site_id="site-a",
                            metric_date=date(2026, 10, 10),
                            source=MetricSource.GA4,
                            users=4,
                        )
                    ],
                )
            assert await database.database[MetricsRepository.collection_name].count_documents({}) == 0
            recovered = await recovery_worker.acquire(
                "site-a", MetricSource.GA4, date(2026, 10, 10), date(2026, 10, 10)
            )
            assert recovered.owner_id != lease.owner_id
            await recovery_worker.release(recovered)
        finally:
            await _reset(database)
            database.close()

    asyncio.run(scenario())
