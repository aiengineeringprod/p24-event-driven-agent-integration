"""Consumer process for the OS-level kill test. Run from backend/ as: python -m tests.integration.crash_worker JSON

Runs one consumer pass against DATABASE_URL and prints one JSON line per checkpoint. With pause_after=N it blocks
after the N-th after_commit checkpoint: the effect is committed, the ack is not sent, and the process waits to be
SIGKILLed by the parent. Not a test module (the name does not start with test_).
"""

import asyncio
import dataclasses
import json
import sys
import time
from datetime import UTC, datetime

from app.broker import PostgresBroker
from app.consumer import Consumer, ConsumerConfig
from app.db import create_engine_for


async def main(args: dict) -> None:
    engine = create_engine_for(args["database_url"])
    commits = 0

    def checkpoint(name: str, message) -> None:
        nonlocal commits
        print(json.dumps({"checkpoint": name, "event_id": str(message.event_id)}), flush=True)
        if name == "after_commit":
            commits += 1
            if args.get("pause_after") == commits:
                time.sleep(600)  # parent sends SIGKILL here

    config = ConsumerConfig(batch_size=args["batch"], lease_seconds=args["lease_seconds"])
    consumer = Consumer(engine, PostgresBroker(), owner=args["owner"], config=config, checkpoint=checkpoint)
    result = await consumer.run_once(now=datetime.now(UTC), tenant_id=args["tenant"])
    print(json.dumps({"result": dataclasses.asdict(result)}), flush=True)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main(json.loads(sys.argv[1])))
