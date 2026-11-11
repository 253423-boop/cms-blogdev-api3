"""MongoDB-backed ownership and transactional writes for Google syncs."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from pymongo import ASCENDING, ReturnDocument
from pymongo.errors import OperationFailure

from app.clients.google.errors import (
    GoogleSyncInProgressError,
    GoogleSyncLeaseLostError,
    GoogleTransactionUnavailableError,
)
from app.core.database import MongoDatabase
from app.models.metrics import MetricRecord, MetricSource
from app.repository.metrics_repository import MetricsRepository


@dataclass(frozen=True)
class GoogleSyncLease:
    """Opaque ownership token for one provider, site, and inclusive date range."""

    site_id: str
    source: MetricSource
    start_date: date
    end_date: date
    owner_id: str
    expires_at: datetime


class GoogleSyncLeaseRepository:
    """Coordinates distributed Google syncs and commits their records atomically."""

    collection_name = "google_sync_leases"

    def __init__(
        self,
        database: MongoDatabase,
        metrics_repository: MetricsRepository,
        lease_duration: timedelta = timedelta(minutes=5),
    ) -> None:
        self._database = database
        self._metrics_repository = metrics_repository
        self._lease_duration = lease_duration

    @property
    def _collection(self):
        return self._database.database[self.collection_name]

    async def acquire(
        self, site_id: str, source: MetricSource, start_date: date, end_date: date
    ) -> GoogleSyncLease:
        """Atomically acquire an expired scope or fail without stealing a live lease."""

        await self._ensure_indexes()
        now = _utc_now()
        owner_id = str(uuid4())
        expires_at = now + self._lease_duration
        scope = _scope(site_id, source, start_date, end_date)
        try:
            document = await self._collection.find_one_and_update(
                {**scope, "$or": [{"expires_at": {"$lte": now}}, {"owner_id": owner_id}]},
                {"$setOnInsert": scope, "$set": {"owner_id": owner_id, "expires_at": expires_at}},
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
        except OperationFailure as error:
            if error.code == 11000:
                raise GoogleSyncInProgressError("A Google sync is already active for this scope") from error
            raise
        if document is None or document["owner_id"] != owner_id:
            raise GoogleSyncInProgressError("A Google sync is already active for this scope")
        return _lease_from_document(document)

    async def renew(self, lease: GoogleSyncLease) -> GoogleSyncLease:
        """Extend a live lease only when it still belongs to this owner."""

        now = _utc_now()
        expires_at = now + self._lease_duration
        document = await self._collection.find_one_and_update(
            {**_scope_from_lease(lease), "owner_id": lease.owner_id, "expires_at": {"$gt": now}},
            {"$set": {"expires_at": expires_at}},
            return_document=ReturnDocument.AFTER,
        )
        if document is None:
            raise GoogleSyncLeaseLostError("Google sync lease expired or belongs to another worker")
        return _lease_from_document(document)

    async def release(self, lease: GoogleSyncLease) -> None:
        """Release only the exact lease owner acquired; another worker is never affected."""

        await self._collection.delete_one({**_scope_from_lease(lease), "owner_id": lease.owner_id})

    async def store(self, lease: GoogleSyncLease, records: list[MetricRecord]) -> None:
        """Commit a complete import only while this owner still holds a live lease."""

        await self._require_transaction_support()
        await self._metrics_repository._ensure_indexes()
        async with await self._database.client.start_session() as session:
            async with session.start_transaction():
                await self._renew_in_transaction(lease, session)
                await self._metrics_repository.upsert_many(records, session)
                await self._renew_in_transaction(lease, session)

    async def _renew_in_transaction(self, lease: GoogleSyncLease, session) -> None:
        now = _utc_now()
        document = await self._collection.find_one_and_update(
            {**_scope_from_lease(lease), "owner_id": lease.owner_id, "expires_at": {"$gt": now}},
            {"$set": {"expires_at": now + self._lease_duration}},
            return_document=ReturnDocument.AFTER,
            session=session,
        )
        if document is None:
            raise GoogleSyncLeaseLostError("Google sync lease expired before metrics could be committed")

    async def _require_transaction_support(self) -> None:
        hello = await self._database.database.command("hello")
        if not hello.get("setName"):
            raise GoogleTransactionUnavailableError(
                "Google sync requires MongoDB replica-set transaction support"
            )

    async def _ensure_indexes(self) -> None:
        await self._collection.create_index(
            [("site_id", ASCENDING), ("source", ASCENDING), ("start_date", ASCENDING), ("end_date", ASCENDING)],
            unique=True,
            name="google_sync_lease_scope",
        )
        await self._collection.create_index(
            [("expires_at", ASCENDING)], name="google_sync_lease_expiry", expireAfterSeconds=0
        )


def _scope(site_id: str, source: MetricSource, start_date: date, end_date: date) -> dict:
    return {
        "site_id": site_id,
        "source": source.value,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
    }


def _scope_from_lease(lease: GoogleSyncLease) -> dict:
    return _scope(lease.site_id, lease.source, lease.start_date, lease.end_date)


def _lease_from_document(document: dict) -> GoogleSyncLease:
    return GoogleSyncLease(
        site_id=document["site_id"],
        source=MetricSource(document["source"]),
        start_date=date.fromisoformat(document["start_date"]),
        end_date=date.fromisoformat(document["end_date"]),
        owner_id=document["owner_id"],
        expires_at=document["expires_at"],
    )


def _utc_now() -> datetime:
    return datetime.now(UTC)
