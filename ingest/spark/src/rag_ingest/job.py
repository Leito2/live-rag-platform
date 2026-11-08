"""Spark Structured Streaming job (PLAN.md §4.2): a thin shell around ``handle_raw_batch``.

``foreachBatch`` hands each 2-second micro-batch to the pure application function. Spark contributes
what it is good at here: Kafka offsets in a checkpoint and the micro-batch loop. All indexing rules are
in ``ragcore.application.indexing`` and are unit-tested without Spark.
"""
import logging
import os
import time

from rag_ingest.metrics import IngestMetrics
from rag_ingest.runtime import build_components
from ragcore.adapters.prometheus import Registry, serve
from ragcore.application.indexing import handle_raw_batch

log = logging.getLogger("kb_ingest")
JARS = "/jars/*"  # Kafka connector JARs baked into the image (PLAN.md §13, R1)


def main() -> None:
    from pyspark.sql import SparkSession  # imported here: pyspark is only installed in the Spark image

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    bootstrap = os.environ["KAFKA_BOOTSTRAP"]
    checkpoint = os.environ.get("CHECKPOINT_DIR", "/checkpoint/kb-ingest")
    components = build_components()
    metrics = IngestMetrics(Registry())
    serve(metrics.registry, int(os.environ.get("METRICS_PORT", "9108")))

    spark = (
        SparkSession.builder.master("local[2]").appName("kb-ingest")
        .config("spark.jars", JARS)
        .config("spark.driver.memory", os.environ.get("SPARK_DRIVER_MEMORY", "768m"))
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("WARN")

    def to_dlq(items: list[tuple[str, str]]) -> None:
        frame = spark.createDataFrame(items, ["value", "key"])
        (frame.write.format("kafka").option("kafka.bootstrap.servers", bootstrap)
         .option("topic", "dlq").save())
        log.warning("sent %d invalid events to the dlq", len(items))

    def process(batch_df, batch_id: int) -> None:
        values = [row.value for row in batch_df.collect()]
        if not values:
            return
        started = time.perf_counter()
        try:
            result = handle_raw_batch(
                values, embedder=components.embedder, indexes=components.indexes,
                versions=components.versions, on_invalid=to_dlq,
                invalidator=components.invalidator,
            )
        except Exception:
            metrics.failed()  # Spark retries the batch; the alert looks at this counter
            raise
        seconds = time.perf_counter() - started
        metrics.observe(result, seconds=seconds, now_ns=time.time_ns())
        log.info("batch %d: %s in %.2fs", batch_id, result, seconds)

    stream = (
        spark.readStream.format("kafka")
        .option("kafka.bootstrap.servers", bootstrap)
        .option("subscribe", "kb-changes")
        .option("startingOffsets", "earliest")
        .option("failOnDataLoss", "false")
        .load()
        .selectExpr("CAST(value AS STRING) AS value")
    )
    query = (
        stream.writeStream.foreachBatch(process)
        .option("checkpointLocation", checkpoint)
        .trigger(processingTime="2 seconds")
        .start()
    )
    query.awaitTermination()


if __name__ == "__main__":
    main()
