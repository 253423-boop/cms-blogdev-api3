"""MongoDB persistence for daily metric records."""

from datetime import UTC, date, datetime, time, timedelta

from pymongo import ASCENDING, ReturnDocument, UpdateOne

from app.core.database import MongoDatabase
from app.models.metrics import MetricQuery, MetricRecord


class MetricsRepository:
    """Persists and retrieves daily metrics without provider-specific logic."""

    collection_name = "daily_metrics"

    def __init__(self, database: MongoDatabase) -> None:
        self._database = database

    @property
    def _collection(self):
        return self._database.database[self.collection_name]

    async def upsert(self, metric: MetricRecord) -> MetricRecord:
        """Store one idempotent daily record, replacing a matching provider record."""

        await self._ensure_indexes()
        document = self._to_document(metric)
        identity = {
            "site_id": document["site_id"],
            "publication_id": document["publication_id"],
            "metric_date": document["metric_date"],
            "source": document["source"],
        }
        stored = await self._collection.find_one_and_update(
            identity,
            {"$set": document},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return self._from_document(stored)

    async def upsert_many(self, metrics: list[MetricRecord], session) -> None:
        """Write a complete import within the caller's MongoDB transaction."""

        if not metrics:
            return
        await self._ensure_indexes()
        operations = []
        for metric in metrics:
            document = self._to_document(metric)
            identity = {
                "site_id": document["site_id"],
                "publication_id": document["publication_id"],
                "metric_date": document["metric_date"],
                "source": document["source"],
            }
            operations.append(UpdateOne(identity, {"$set": document}, upsert=True))
        await self._collection.bulk_write(operations, ordered=True, session=session)

    async def find_for_site(self, query: MetricQuery) -> list[MetricRecord]:
        """Return only site-wide records in chronological order."""

        filters = self._query_filters(query)
        filters["publication_id"] = None
        cursor = self._collection.find(filters).sort(
            [("metric_date", ASCENDING), ("publication_id", ASCENDING)]
        )
        return [self._from_document(document) async for document in cursor]

    async def find_for_publication(
        self, query: MetricQuery, publication_id: str
    ) -> list[MetricRecord]:
        """Return historical records for one publication in chronological order."""

        filters = self._query_filters(query)
        filters["publication_id"] = publication_id
        cursor = self._collection.find(filters).sort("metric_date", ASCENDING)
        return [self._from_document(document) async for document in cursor]

    async def _ensure_indexes(self) -> None:
        """Create indexes on first write so read-only health remains non-mutating."""

        await self._collection.create_index(
            [("site_id", ASCENDING), ("publication_id", ASCENDING), ("metric_date", ASCENDING), ("source", ASCENDING)],
            unique=True,
            name="daily_metric_identity",
        )
        await self._collection.create_index(
            [("site_id", ASCENDING), ("metric_date", ASCENDING), ("source", ASCENDING)],
            name="site_date_source",
        )

    @staticmethod
    def _query_filters(query: MetricQuery) -> dict:
        filters: dict = {
            "site_id": query.site_id,
            "metric_date": {
                "$gte": _to_datetime(query.start_date),
                "$lt": _to_datetime(query.end_date + timedelta(days=1)),
            },
        }
        if query.source is not None:
            filters["source"] = query.source.value
        return filters

    @staticmethod
    def _to_document(metric: MetricRecord) -> dict:
        document = metric.model_dump(mode="json")
        document["metric_date"] = _to_datetime(metric.metric_date)
        document["source"] = metric.source.value
        return document

    @staticmethod
    def _from_document(document: dict) -> MetricRecord:
        document = document.copy()
        document.pop("_id", None)
        document["metric_date"] = document["metric_date"].date()
        return MetricRecord.model_validate(document)


def _to_datetime(value: date) -> datetime:
    """Store UTC midnight for a provider's daily aggregation date."""

    return datetime.combine(value, time.min, tzinfo=UTC)
