"""MongoDB client lifecycle management."""

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from app.core.config import Settings


class MongoDatabase:
    """Owns the asynchronous MongoDB client used by infrastructure repositories."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: AsyncIOMotorClient | None = None

    def connect(self) -> None:
        """Create the client; MongoDB itself is contacted only when an operation runs."""

        self._client = AsyncIOMotorClient(
            self._settings.mongodb_uri,
            serverSelectionTimeoutMS=self._settings.mongodb_server_selection_timeout_ms,
        )

    @property
    def database(self) -> AsyncIOMotorDatabase:
        """Return the configured database after application startup."""

        if self._client is None:
            raise RuntimeError("MongoDB client is not initialized")
        return self._client[self._settings.mongodb_database]

    @property
    def client(self) -> AsyncIOMotorClient:
        """Return the initialized client for session-based infrastructure work."""

        if self._client is None:
            raise RuntimeError("MongoDB client is not initialized")
        return self._client

    async def ping(self) -> bool:
        """Check whether the configured MongoDB server accepts commands."""

        try:
            await self.database.command("ping")
        except Exception:
            return False
        return True

    def close(self) -> None:
        """Release MongoDB client resources."""

        if self._client is not None:
            self._client.close()
            self._client = None
