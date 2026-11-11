"""MongoDB availability repository."""

from app.core.database import MongoDatabase


class HealthRepository:
    """Encapsulates the MongoDB operation used by health checks."""

    def __init__(self, database: MongoDatabase) -> None:
        self._database = database

    async def is_database_available(self) -> bool:
        """Return whether MongoDB responds to a ping command."""

        return await self._database.ping()
