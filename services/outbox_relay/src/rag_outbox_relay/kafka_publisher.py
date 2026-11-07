"""Kafka-protocol side of the relay (Redpanda locally, any Kafka API in production)."""
from confluent_kafka import KafkaError, Producer
from confluent_kafka.admin import AdminClient, NewTopic

from rag_outbox_relay.relay import TOPIC, PublishError


class KafkaPublisher:
    def __init__(self, bootstrap_servers: str):
        self._producer = Producer(
            {
                "bootstrap.servers": bootstrap_servers,
                "enable.idempotence": True,
                "acks": "all",
                "linger.ms": 5,
            }
        )
        self._errors: list[str] = []

    def _on_delivery(self, err: KafkaError | None, _msg) -> None:
        if err is not None:
            self._errors.append(str(err))

    def publish(self, topic: str, key: bytes, value: bytes) -> None:
        self._producer.produce(topic, key=key, value=value, on_delivery=self._on_delivery)
        self._producer.poll(0)

    def flush(self) -> None:
        remaining = self._producer.flush(10)
        errors, self._errors = self._errors, []
        if remaining or errors:
            raise PublishError(f"{remaining} undelivered, errors={errors[:3]}")


def ensure_topics(bootstrap_servers: str) -> None:
    """Create ``kb-changes`` (3 partitions, key = doc_id) and ``dlq`` if missing (PLAN.md §3.3)."""
    admin = AdminClient({"bootstrap.servers": bootstrap_servers})
    topics = [
        NewTopic(TOPIC, num_partitions=3, replication_factor=1),
        NewTopic("dlq", num_partitions=1, replication_factor=1),
    ]
    futures = admin.create_topics(topics)
    for future in futures.values():
        try:
            future.result()
        except Exception as exc:  # topic already exists is fine
            if "TOPIC_ALREADY_EXISTS" not in str(exc):
                raise
