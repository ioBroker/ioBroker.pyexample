# ioBroker.pyexample

Example ioBroker adapter written in Python. It exists to show how such an adapter is built, with
something small enough to read in one sitting: it publishes a simulated temperature, accepts a
switch command and answers a `ping` message. Interval and amplitude are configured in the admin
UI, exactly as for a Node.js adapter.

> **Status: example.** Not meant for production use and not published to npm.

## Requirements

- **js-controller 8.0.2 or newer.** It starts Python adapters, and takes their start file from
  `main` in `package.json`.
- **py-controller 0.1.2 or newer, on the same host.** js-controller only checks whether the
  virtual environment of a Python adapter exists, it never builds one. py-controller does, from
  `python/pyproject.toml`, below `iobroker-data/py/<adapter>/`. Without it the instance is never
  started.

## What makes it a Python adapter

The repository is an ordinary ioBroker adapter -- npm package, `io-package.json`,
`admin/jsonConfig.json` -- with these differences:

| Where                   | What                                                                                             |
| ----------------------- | ------------------------------------------------------------------------------------------------ |
| `io-package.json`       | `"platform": "Python"`. This is the one field that selects the Python start path.                |
| `io-package.json`       | `py-controller` and `js-controller >=8.0.2` in `common.dependencies`.                            |
| `io-package.json`       | `"compact": false`, no `common.main` (the schema rejects it for Python), no `nodeProcessParams`. |
| `package.json`          | `"main": "python/pyexample/__main__.py"`. The layout `python/<module>/__main__.py` is required.  |
| `package.json`          | No `dependencies`, in particular no `@iobroker/adapter-core`.                                    |
| `python/pyproject.toml` | The Python dependencies, among them the SDK [`iobroker`](https://pypi.org/project/iobroker/).     |

```text
iobroker.pyexample/
├── io-package.json
├── package.json               # "main" points at python/pyexample/__main__.py
├── admin/
│   └── jsonConfig.json
└── python/
    ├── pyproject.toml         # dependencies, py-controller builds the venv from it
    └── pyexample/
        ├── __main__.py        # entry point
        └── adapter.py         # the adapter
```

js-controller starts the adapter as `python -u -m pyexample --instance 0 --loglevel info` from the
`python/` directory, with the interpreter of the virtual environment. The database settings come
through environment variables (`IOB_STATES_*`, `IOB_OBJECTS_*`); the SDK reads them itself. The
full contract is in
[js-controller's doc/PYTHON.md](https://github.com/ioBroker/ioBroker.js-controller/blob/master/doc/PYTHON.md).

## The code

[`python/pyexample/adapter.py`](python/pyexample/adapter.py) is the whole adapter. A subclass of
`iobroker.Adapter` overrides the hooks it needs, and `__main__.py` calls `run()`:

```python
from iobroker import Adapter

class PyExampleAdapter(Adapter):
    async def on_ready(self) -> None:
        await self.subscribe_states("*")
        await self.set_state("info.connection", True, ack=True)

PyExampleAdapter("pyexample").run()
```

What the base class does by itself: read the instance configuration and decrypt
`encryptedNative`, keep `alive`, `connected`, `uptime` and `memRss` current, answer the
controller's `sigKill`, restore subscriptions after a lost database and exit with the codes the
controller expects.

### For those who know `@iobroker/adapter-core`

| adapter-core (JavaScript)                              | SDK (Python)                                                                       |
| ------------------------------------------------------ | ---------------------------------------------------------------------------------- |
| `onReady` / `onStateChange` / `onMessage` / `onUnload` | `on_ready` / `on_state_change` / `on_message` / `on_unload`, all `async`           |
| `this.config`                                          | `self.config`, a dict, `encryptedNative` already decrypted                         |
| `this.log.info(...)`                                   | `self.log.info(...)`                                                               |
| `await this.setState(id, val, true)`                   | `await self.set_state(id, val, ack=True)`                                          |
| `await this.setForeignState(...)`                      | `await self.set_foreign_state(...)`                                                |
| `await this.getState(id)`                              | `await self.get_state(id)`                                                         |
| `await this.setObjectNotExists(id, obj)`               | `await self.set_object_not_exists(id, obj)`                                        |
| `this.subscribeStates('*')`                            | `await self.subscribe_states("*")`                                                 |
| `this.sendTo(...)` / answering with `obj.callback`     | `await self.send_to(...)` / `await self.reply(msg, result)`                        |
| `this.terminate()`                                     | `self.terminate()`                                                                 |
| `this.setTimeout` / `this.setInterval`                 | no wrapper: a task with `asyncio.create_task(...)` and `await asyncio.sleep(...)` |

The full reference is [docs/API.md of the SDK](https://github.com/ioBroker/iobroker-python/blob/main/docs/API.md).

Timers need care: adapter-core clears `this.setTimeout` and `this.setInterval` on unload by itself,
the SDK does not. A task started in `on_ready` is cancelled in `on_unload`, as this adapter does
with `self._worker`.

`on_ready` must return. Startup is not finished until it does, so anything that runs as long as
the adapter goes into a task started there, not into a loop in its body.

## Blocking calls and threads

The SDK runs every hook and every call in **one asyncio event loop**. Whatever blocks that loop
stops everything else in the process for as long as it blocks:

- **The heartbeat stops.** `alive` is written every 15 seconds and expires after 25. A loop blocked
  for longer makes admin show the instance as not running, although its process is there.
  `eventLoopLag` of the instance shows afterwards that this was the cause.
- **A stop is not seen.** The `sigKill` from the controller is not answered, the process is killed
  after `common.stopTimeout`, and `on_unload` never runs.
- **Messages and state changes wait** until the loop runs again.

So:

- **Never `time.sleep()`**, always `await asyncio.sleep()`.
- **Synchronous libraries go into a thread**: `requests`, serial or socket reads, vendor SDKs, long
  computations. `await asyncio.to_thread(func, *args)` runs them in a worker thread and waits
  without blocking. `_read_sensor` and `_measure` in `adapter.py` show it. Better still is the
  asyncio counterpart of the library, e.g. `aiohttp` or `httpx` instead of `requests`.
- **The SDK is not thread-safe.** Code running in another thread -- a function given to
  `asyncio.to_thread`, or a callback a library calls from its own thread (MQTT clients, serial
  readers, BLE stacks) -- must not call `self.set_state` or any other SDK method. It returns its
  result to the event loop, or hands the call over:

  ```python
  async def on_ready(self) -> None:
      self._loop = asyncio.get_running_loop()
      client.on_message = self._on_library_message   # called from the library's thread

  def _on_library_message(self, topic: str, value: float) -> None:
      asyncio.run_coroutine_threadsafe(self.set_state(topic, value, ack=True), self._loop)
  ```

## Running it

Install py-controller and this adapter, then add an instance. js-controller starts, supervises and
stops it like any other adapter, so `iobroker start pyexample.0` and `iobroker stop pyexample.0`
work as usual.

To debug, stop the instance and start it by hand from its environment, in the `python/` directory
of the installed adapter. Without the environment variables of js-controller, the SDK reads the
database settings from `iobroker.json`:

```bash
IOB_CONFIG=/opt/iobroker/iobroker-data/iobroker.json \
  /opt/iobroker/iobroker-data/py/pyexample/venv/bin/python -m pyexample --instance 0
```

## Related

- [iobroker-python](https://github.com/ioBroker/iobroker-python): the SDK
- [ioBroker.py-controller](https://github.com/ioBroker/ioBroker.py-controller): builds and maintains the environments
- [ioBroker.python](https://github.com/ioBroker/ioBroker.python): logic scripts in Python, a larger Python adapter

## License

MIT
