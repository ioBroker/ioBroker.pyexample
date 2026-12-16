"""A complete, if small, ioBroker adapter written in Python.

It stands in for a real device driver: it publishes a reading, accepts a
switch command and answers messages. Everything a production adapter needs is
present, only the device behind it is simulated.

Configuration comes from the instance object's ``native`` section, which the
admin UI edits through ``admin/jsonConfig.json`` -- exactly as for a Node
adapter.
"""

from __future__ import annotations

import asyncio
import math
import time

from iobroker import Adapter, Message, State


class PyExampleAdapter(Adapter):
    async def on_ready(self) -> None:
        # native comes from the instance object; the defaults keep the adapter
        # working even when it has never been configured.
        self.interval = float(self.config.get("interval") or 3)
        self.amplitude = float(self.config.get("amplitude") or 2)

        await self.set_object_not_exists(
            "temperature",
            {
                "type": "state",
                "common": {
                    "name": "Temperature",
                    "type": "number",
                    "role": "value.temperature",
                    "unit": "°C",
                    "read": True,
                    "write": False,
                },
            },
        )
        await self.set_object_not_exists(
            "switch",
            {
                "type": "state",
                "common": {
                    "name": "Switch",
                    "type": "boolean",
                    "role": "switch",
                    "read": True,
                    "write": True,
                },
            },
        )

        # Only our own states -- anything else would be noise.
        await self.subscribe_states("*")
        await self.set_state("info.connection", True, ack=True)

        self._worker = asyncio.create_task(self._measure())
        self.log.info(
            f"Publishing every {self.interval}s with amplitude {self.amplitude}"
        )

    def _read_sensor(self) -> float:
        """Stands in for a synchronous driver call: a serial read, ``requests.get``, a vendor library.

        Such a call blocks. Made directly in a coroutine, it would stop the whole adapter while it
        waits -- the heartbeat, ``sigKill``, messages and state changes all run in the same event
        loop. That is why ``_measure`` runs it in a worker thread with ``asyncio.to_thread``.

        Running in that thread, it must not call the adapter: the SDK is not thread-safe. It only
        returns the value, and the event loop writes it.
        """
        time.sleep(0.2)  # the time a real device takes to answer
        return round(20 + self.amplitude * math.sin(time.time() / 10), 2)

    async def _measure(self) -> None:
        """Polls the simulated device every ``interval`` seconds."""
        while True:
            value = await asyncio.to_thread(self._read_sensor)
            # ack=True: a confirmed reading, not a command.
            await self.set_state("temperature", value, ack=True)
            # asyncio.sleep, never time.sleep: this one lets the event loop run meanwhile.
            await asyncio.sleep(self.interval)

    async def on_state_change(self, id: str, state: State | None) -> None:
        if state is None:
            self.log.debug(f"{id} deleted or expired")
            return
        # ack=False means somebody wants something switched. Confirming with
        # ack=True is what stops the command from bouncing back at us.
        if not state.ack and id.endswith(".switch"):
            self.log.info(f"Switch command: {state.val}")
            await self.set_state("switch", state.val, ack=True)

    async def on_message(self, msg: Message) -> None:
        if msg.command == "ping":
            await self.reply(msg, {"pong": True})
        else:
            self.log.debug(f"Unhandled command '{msg.command}' from {msg.from_}")

    async def on_unload(self) -> None:
        worker = getattr(self, "_worker", None)
        if worker:
            worker.cancel()
        self.log.info("Stopped")
